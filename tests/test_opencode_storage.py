"""Isolated CLI fixtures for OpenCode's three on-disk formats."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "fast_edit.py"


class OpenCodeStorageTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.cwd = self.root / "project"
        self.cwd.mkdir()
        self.data = self.root / "data" / "opencode"
        self.data.mkdir(parents=True)

    def cli(self, *args, current=None):
        env = {**os.environ, "HOME": str(self.root), "XDG_DATA_HOME": str(self.data.parent)}
        env.pop("OPENCODE_SESSION_ID", None)
        if current:
            env["OPENCODE_SESSION_ID"] = current
        binary = os.environ.get("FE_TEST_BIN")
        command = [binary] if binary else [sys.executable, "-B", str(CLI)]
        p = subprocess.run(
            [*command, *args],
            cwd=self.cwd, env=env, capture_output=True, text=True, check=False,
        )
        return json.loads(p.stdout or p.stderr)

    def v2_db(self):
        db = sqlite3.connect(self.data / "opencode.db")
        self.addCleanup(db.close)
        db.executescript("""
            create table session_v2(id text primary key, directory text, time_updated integer);
            create table session_message(id text primary key, session_id text, type text,
                seq integer, time_created integer, time_updated integer, data text);
            create table session_part(message_id text, session_id text, ordinal integer,
                type text, call_id text, time_created integer, time_updated integer, data text);
        """)
        for sid, directory in (("ses_current", self.cwd), ("ses_other", self.root / "other")):
            db.execute("insert into session_v2 values(?,?,?)", (sid, str(directory), 5))
        for i, (mid, sid, role, body) in enumerate((
            ("msg_old", "ses_current", "user", "older\nrecord\n"),
            ("msg_now", "ses_current", "user", "newer\nrecord\n"),
            ("msg_assistant", "ses_current", "assistant", "do\nnot\ncopy"),
            ("msg_other", "ses_other", "user", "other\nworkspace"),
        ), 1):
            db.execute("insert into session_message values(?,?,?,?,?,?,?)",
                       (mid, sid, role, i, i, i, json.dumps({"text": body})))
        db.commit()
        return db

    def test_v2_user_body_and_scope(self):
        db = self.v2_db()
        result = self.cli("save-pasted", "record.txt", "--min-lines", "2")
        self.assertEqual(result["msg_id"], "msg_now")
        self.assertEqual((self.cwd / "record.txt").read_bytes(), b"newer\nrecord\n")
        result = self.cli("save-pasted", "record.txt", "--min-lines", "2", "--nth", "2",
                          current="ses_current")
        self.assertEqual(result["msg_id"], "msg_old")
        for mid in ("msg_assistant", "msg_other", "../msg_other"):
            result = self.cli("save-pasted", "untouched", "--session", "ses_current",
                              "--min-lines", "1", "--msg-id", mid)
            self.assertEqual(result["status"], "error")
            self.assertFalse((self.cwd / "untouched").exists())
        db.execute("update session_v2 set directory=?", (str(self.cwd),))
        db.commit()
        result = self.cli("save-pasted", "untouched", "--min-lines", "1")
        self.assertEqual(result["status"], "error")
        self.assertIn("--session", result["message"])
        entries = self.cli("save-pasted", "--list", "--min-lines", "2")["entries"]
        self.assertEqual([entry["msg_id"] for entry in entries], ["msg_other", "msg_now", "msg_old"])
        for entry in entries:
            self.assertEqual(set(entry), {"session_id", "msg_id", "lines", "time_created"})
        self.assertEqual(self.cli("save-pasted", "record.txt", "--msg-id", "msg_now",
                                  "--min-lines", "2")["status"], "ok")

    def test_raw_preserves_submitted_message_and_rejects_extract(self):
        db = self.v2_db()
        body = 'Intro\n\n```python\nvalue = 1\n```\n'
        db.execute("update session_message set data=? where id='msg_now'",
                   (json.dumps({"text": body}),))
        db.commit()
        (self.cwd / "record.txt").write_text("previous")
        args = ("save-pasted", "record.txt", "--msg-id", "msg_now", "--min-lines", "1")
        result = self.cli(*args, "--raw")
        self.assertEqual(result["status"], "ok")
        self.assertEqual((self.cwd / "record.txt").read_bytes(), body.encode())
        result = self.cli(*args, "--raw", "--extract")
        self.assertEqual(result["status"], "error")
        self.assertEqual((self.cwd / "record.txt").read_bytes(), body.encode())
        self.assertEqual(self.cli("restore", "record.txt")["status"], "ok")
        self.assertEqual((self.cwd / "record.txt").read_text(), "previous")

    def test_v2_recover_part_normalization_and_safe_destination(self):
        db = self.v2_db()
        outside = self.root / "elsewhere" / "same.txt"
        for ordinal, name, state, path, content in (
            (1, "write", "completed", str(outside), "older\n"),
            (2, "write", "completed", "same.txt", "latest\n"),
            (3, "write", "error", "same.txt", "failed\n"),
            (4, "edit", "completed", "edit.txt", "patch\n"),
        ):
            raw = {"type": "tool", "id": f"call_{ordinal}", "name": name,
                   "state": {"status": state, "input": {"path": path, "content": content}},
                   "time": {"completed": ordinal}}
            db.execute("insert into session_part values(?,?,?,?,?,?,?,?)",
                       ("msg_assistant", "ses_current", ordinal, "tool", None,
                        ordinal, ordinal, json.dumps(raw)))
        shell = {
            "type": "tool", "name": "shell", "id": "call_shell",
            "state": {"status": "completed", "input": {
                "command": "cat > via-shell.txt <<'EOF'\nfixture\nEOF"}},
            "time": {"completed": 5},
        }
        db.execute("insert into session_part values(?,?,?,?,?,?,?,?)",
                   ("msg_assistant", "ses_current", 5, "tool", None, 5, 5, json.dumps(shell)))
        db.commit()
        result = self.cli("recover", "same.txt", "--session", "ses_current")
        self.assertEqual(result["status"], "ok")
        self.assertEqual((self.cwd / "same.txt").read_text(), "latest\n")
        result = self.cli("recover", "same.txt", "--session", "ses_current", "--nth", "2")
        self.assertEqual(result["status"], "ok")
        self.assertEqual((self.cwd / "same.txt").read_text(), "older\n")
        self.assertFalse(outside.exists())
        self.assertEqual(self.cli("recover", "edit.txt", "--session", "ses_current")["mode"],
                         "edit-replay")
        self.assertEqual(self.cli("recover", "./same.txt", "--session", "ses_current",
                                  "--list")["matches"], 1)
        self.assertEqual(self.cli("recover", "via-shell.txt", "--session", "ses_current")
                         ["recovered_from"]["tool"], "bash/cat")
        self.assertEqual((self.cwd / "via-shell.txt").read_text(), "fixture")

    def test_old_sqlite_message_and_part(self):
        db = sqlite3.connect(self.data / "opencode.db")
        self.addCleanup(db.close)
        db.executescript("""
            create table message(id text, session_id text, time_created integer, data text);
            create table part(id text, message_id text, session_id text, time_created integer, data text);
        """)
        db.execute("insert into message values('msg_legacy','ses_legacy',1,?)",
                   (json.dumps({"role": "user"}),))
        db.execute("insert into part values('prt_legacy','msg_legacy','ses_legacy',1,?)",
                   (json.dumps({"type": "text", "text": "legacy\nmessage"}),))
        db.execute("insert into part values('prt_write','msg_write','ses_legacy',2,?)",
                   (json.dumps({"type": "tool", "tool": "write", "state": {"status": "completed",
                       "input": {"filePath": "old.txt", "content": "old\n"}, "time": {"end": 2}}}),))
        db.commit()
        result = self.cli("save-pasted", "record.txt", "--session", "ses_legacy",
                          "--min-lines", "2")
        self.assertEqual(result["part_id"], "prt_legacy")
        self.assertEqual(self.cli("recover", "old.txt", "--session", "ses_legacy")["status"], "ok")
        self.assertEqual((self.cwd / "old.txt").read_text(), "old\n")

    def test_legacy_json_directory_and_traversal(self):
        root = self.data / "storage"
        messages = root / "message" / "ses_old"
        parts = root / "part" / "msg_old"
        messages.mkdir(parents=True)
        parts.mkdir(parents=True)
        (messages / "msg_old.json").write_text('{"id":"msg_old","role":"user"}')
        (parts / "prt_old.json").write_text(json.dumps(
            {"id": "prt_old", "type": "text", "text": "legacy\nbody"}))
        (parts / "prt_write.json").write_text(json.dumps(
            {"id": "prt_write", "type": "tool", "tool": "write",
             "state": {"status": "completed", "input": {"filePath": "old.txt", "content": "body"}}}))
        result = self.cli("save-pasted", "record.txt", "--msg-id", "msg_old", "--min-lines", "2")
        self.assertEqual(result["part_id"], "prt_old")
        self.assertEqual(self.cli("recover", "old.txt", "--session", "ses_old")["status"], "ok")
        self.assertEqual(self.cli("recover", "old.txt", "--session", "../ses_old")["status"], "error")


if __name__ == "__main__":
    unittest.main()
