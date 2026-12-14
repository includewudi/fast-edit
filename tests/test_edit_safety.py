# unittest initializes the fixture in setUp before each test method.
# pyright: reportUninitializedInstanceVariable=false
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import edit  # noqa: E402
import verify  # noqa: E402


BASE = b"one\r\ntwo\r\nthree"


def replacement(start, content="replacement\n"):
    return {"action": "replace-lines", "start": start, "end": start, "content": content}


class EditSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.backup_dir = str(root / "backups")
        backups = patch.object(verify, "BACKUP_DIR", self.backup_dir)
        backups.start()
        self.addCleanup(backups.stop)
        self.first = root / "first.py"
        self.second = root / "second.py"
        self.first.write_bytes(BASE)
        self.second.write_bytes(BASE)

    def cli(self, *argv, stdin=None):
        bootstrap = (
            "import sys, fast_edit, verify\n"
            "verify.BACKUP_DIR = sys.argv.pop(1)\n"
            "fast_edit.main()\n"
        )
        return subprocess.run(
            [sys.executable, "-B", "-c", bootstrap, self.backup_dir, *argv],
            input=stdin, capture_output=True, text=True, check=False, cwd=ROOT,
        )

    def batch(self, first, second):
        return {"files": [
            {"file": self.first, "edits": first},
            {"file": self.second, "edits": second},
        ]}

    def backups(self, target):
        return verify.list_backups(target)["backups"]

    def test_show_checksum_preserves_line_endings_and_missing_final_newline(self):
        shown = edit.show(self.first, 2, 2)
        self.assertEqual(shown["content"], "2\ttwo")
        self.assertEqual(shown["sha256"], hashlib.sha256(BASE).hexdigest())

    def test_old_show_checksum_rejects_a_shifted_file(self):
        expected = hashlib.sha256(BASE).hexdigest()
        shifted = b"added\r\n" + BASE
        self.first.write_bytes(shifted)
        result = self.cli("replace", str(self.first), "2", "2", "replacement",
                          "--expect-sha256", expected)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHA-256", json.loads(result.stderr)["message"])
        self.assertEqual(self.first.read_bytes(), shifted)
        self.assertEqual(self.backups(self.first), [])

    def test_insert_and_delete_require_a_value_when_flag_is_present(self):
        for command in (("insert", "1", "new"), ("delete", "1", "1")):
            with self.subTest(command=command):
                result = self.cli(command[0], str(self.first), *command[1:], "--expect-sha256")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.first.read_bytes(), BASE)

    def test_batch_checksum_checks_every_file_before_writes(self):
        spec = self.batch([replacement(1)], [replacement(1)])
        expected = edit.show(self.second, 1, 1)["sha256"]
        spec["files"][1]["expect_sha256"] = expected
        shifted = b"added\r\n" + BASE
        self.second.write_bytes(shifted)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            edit.batch(spec)
        self.assertEqual(self.first.read_bytes(), BASE)
        self.assertEqual(self.second.read_bytes(), shifted)
        self.assertEqual(self.backups(self.first), [])
        self.assertEqual(self.backups(self.second), [])

    def test_successful_batch_keeps_each_original_available_for_restore(self):
        spec = self.batch([replacement(1)], [replacement(2)])
        spec["files"][0]["expect_sha256"] = edit.show(self.first, 1, 1)["sha256"]
        self.assertEqual(edit.batch(spec)["files"], 2)
        self.assertEqual(self.first.read_bytes(), b"replacement\r\ntwo\r\nthree")
        self.assertEqual(self.second.read_bytes(), b"one\r\nreplacement\r\nthree")
        for target in (self.first, self.second):
            self.assertEqual(verify.restore(target)["status"], "ok")
            self.assertEqual(target.read_bytes(), BASE)

    def test_paste_over_existing_file_creates_one_restore_point(self):
        pasted = self.cli("paste", str(self.first), "--stdin", stdin="new content\n")
        self.assertEqual(pasted.returncode, 0, pasted.stderr)
        self.assertEqual(json.loads(pasted.stdout)["lines"], 1)
        self.assertEqual(self.first.read_bytes(), b"new content\n")
        self.assertEqual(len(self.backups(self.first)), 1)
        restored = self.cli("restore", str(self.first))
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(self.first.read_bytes(), BASE)

    def test_paste_can_restore_a_non_utf8_original_byte_for_byte(self):
        original = b"\x00\xff\r\n\x9f"
        self.first.write_bytes(original)
        pasted = self.cli("paste", str(self.first), "--stdin", stdin="text\n")
        self.assertEqual(pasted.returncode, 0, pasted.stderr)
        restored = self.cli("restore", str(self.first))
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(json.loads(restored.stdout)["lines"], 2)
        self.assertEqual(self.first.read_bytes(), original)

    def test_invalid_second_file_leaves_all_targets_and_backups_intact(self):
        with self.assertRaises(ValueError):
            edit.batch(self.batch([replacement(1)], [replacement(4)]))
        for target in (self.first, self.second):
            self.assertEqual(target.read_bytes(), BASE)
            self.assertEqual(self.backups(target), [])

    def test_failed_edit_preserves_last_successful_restore_point(self):
        edit.replace(self.first, 2, 2, "edited")
        backups = self.backups(self.first)
        with self.assertRaises(ValueError):
            edit.delete(self.first, 5, 5)
        self.assertEqual(self.backups(self.first), backups)
        self.assertEqual(verify.restore(self.first)["status"], "ok")
        self.assertEqual(self.first.read_bytes(), BASE)

    def test_partial_write_error_rolls_back_and_preserves_prior_history(self):
        edit.replace(self.first, 2, 2, "previous")
        first_before_batch = self.first.read_bytes()
        backups_before_batch = self.backups(self.first)
        write_file = edit.write_file

        def fail_second_target(target, content, *args, **kwargs):
            if Path(target) == self.second:
                raise PermissionError("simulated device failure")
            return write_file(target, content, *args, **kwargs)

        with patch.object(edit, "write_file", side_effect=fail_second_target):
            with self.assertRaisesRegex(PermissionError, "simulated device failure"):
                edit.batch(self.batch([replacement(1)], [replacement(1)]))
        self.assertEqual(self.first.read_bytes(), first_before_batch)
        self.assertEqual(self.second.read_bytes(), BASE)
        self.assertEqual(self.backups(self.first), backups_before_batch)
        self.assertEqual(self.backups(self.second), [])

    def test_write_does_not_overwrite_a_change_after_preflight(self):
        write_file = edit.write_file
        changed = b"changed independently\r\n" + BASE

        def change_second_target(target, content, *args, **kwargs):
            if Path(target) == self.second:
                self.second.write_bytes(changed)
            return write_file(target, content, *args, **kwargs)

        with patch.object(edit, "write_file", side_effect=change_second_target):
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                edit.batch(self.batch([replacement(1)], [replacement(1)]))
        self.assertEqual(self.first.read_bytes(), BASE)
        self.assertEqual(self.second.read_bytes(), changed)
        self.assertEqual(self.backups(self.first), [])
        self.assertEqual(self.backups(self.second), [])
