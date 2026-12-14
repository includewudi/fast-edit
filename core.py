"""
Core file I/O utilities for fast-edit.
Provides atomic file operations with cross-platform support.
"""
import hashlib
import os
import tempfile


def read_lines(filepath):
    """Read file and return list of lines (preserving line endings)."""
    abs_path = os.path.abspath(filepath)
    with open(abs_path, "r", encoding="utf-8", newline="") as f:
        return f.readlines()


def content_sha256(content):
    if not isinstance(content, bytes):
        if not isinstance(content, str):
            content = "".join(content)
        content = content.encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def check_sha256(filepath, actual, expected):
    if expected is None:
        return
    if not isinstance(expected, str) or len(expected) != 64 or any(
        ch not in "0123456789abcdefABCDEF" for ch in expected
    ):
        raise ValueError("Expected SHA-256 must be a 64-digit hexadecimal string")
    if actual != expected.lower():
        raise ValueError(f"SHA-256 mismatch for {filepath}: file changed, run show again")


def file_sha256(filepath):
    with open(filepath, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write_file(filepath, content, *, expect_sha256=None):
    """
    Atomic write: write to temp file, then rename.
    Supports bytes, text, and lists of text lines.
    """
    abs_path = os.path.abspath(filepath)
    dir_path = os.path.dirname(abs_path) or "."
    
    # Ensure directory exists
    os.makedirs(dir_path, exist_ok=True)
    
    # Write to temp file first
    fd, tmp_path = tempfile.mkstemp(dir=dir_path)
    try:
        if isinstance(content, bytes):
            with os.fdopen(fd, "wb") as f:
                f.write(content)
        else:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                if isinstance(content, list):
                    f.writelines(content)
                else:
                    f.write(content)
        
        # Preserve original file permissions if exists
        if os.path.exists(abs_path):
            os.chmod(tmp_path, os.stat(abs_path).st_mode)
        
        # Recheck after preparing the sibling temp file, just before replacement.
        if expect_sha256 is not None:
            check_sha256(abs_path, file_sha256(abs_path), expect_sha256)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def detect_line_ending(lines):
    """Detect dominant line ending style (LF or CRLF)."""
    if not lines:
        return "\n"
    crlf_count = sum(1 for line in lines if line.endswith("\r\n"))
    return "\r\n" if crlf_count > len(lines) // 2 else "\n"


def normalize_content(content, line_ending):
    """Normalize content to use consistent line endings."""
    if not content:
        return ""
    result = []
    for line in content.splitlines(True):
        stripped = line.rstrip("\r\n")
        result.append(stripped + line_ending)
    return "".join(result)


def validate_range(start, end, total, command):
    """Validate line range for edit operations."""
    if start < 1:
        raise ValueError(f"{command}: start must be >= 1, got {start}")
    if end < start:
        raise ValueError(f"{command}: end ({end}) must be >= start ({start})")
    if start > total:
        raise ValueError(f"{command}: start ({start}) exceeds file length ({total} lines)")
    if end > total:
        raise ValueError(f"{command}: end ({end}) exceeds file length ({total} lines)")
