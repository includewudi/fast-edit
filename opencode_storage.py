"""Read OpenCode history without importing OpenCode or changing its database.

OpenCode v2 stores user text on session_message and tool calls on session_part.
The older stores keep text and tool calls in part rows or JSON part files.
"""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3


def _data_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "opencode"


@contextmanager
def _database(data_dir):
    path = data_dir / "opencode.db"
    if not path.is_file():
        yield None, set()
        return
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("BEGIN")
            tables = {row[0] for row in db.execute(
                "select name from sqlite_master where type = 'table'"
            )}
            yield db, tables
    except sqlite3.Error as exc:
        raise ValueError(f"Cannot read OpenCode history database: {exc}") from exc


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid OpenCode session or message ID.")
    return value


def _scope(session_id, msg_id=None):
    session_id = session_id or os.environ.get("OPENCODE_SESSION_ID")
    return (_identifier(session_id) if session_id else None,
            _identifier(msg_id) if msg_id else None)


def _load_json(raw):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_json(path, root):
    try:
        if path.resolve().is_relative_to(root.resolve()):
            return _load_json(path.read_text(encoding="utf-8"))
    except (OSError, RuntimeError, UnicodeError):
        pass
    return {}


def _sessions(db, tables, storage, directory=None, session_id=None):
    result = {}
    for table in ("session_v2", "session"):
        if table not in tables:
            continue
        query = f"select id, directory, time_updated from {table}"
        args = ()
        if session_id:
            query, args = query + " where id = ?", (session_id,)
        elif not directory:
            continue
        for sid, cwd, stamp in db.execute(query, args):
            canonical = os.path.realpath(cwd)
            if not directory or canonical == directory:
                result.setdefault(sid, (canonical, stamp))
    if session_id in result:
        return result
    index = storage / "session"
    for path in index.glob(f"*/{session_id or 'ses_*'}.json"):
        data = _read_json(path, index)
        cwd = data.get("directory")
        if not cwd or (directory and os.path.realpath(cwd) != directory):
            continue
        stamp = (data.get("time") or {}).get("updated") or 0
        result.setdefault(path.stem, (os.path.realpath(cwd), stamp))
    return result


def _legacy_messages(storage, session_ids, msg_id=None):
    root = storage / "message"
    if session_ids:
        dirs = (root / _identifier(sid) for sid in session_ids)
    elif msg_id:
        dirs = (p for p in root.glob("ses_*") if p.is_dir())
    else:
        return
    for directory in dirs:
        for path in directory.glob(f"{msg_id or 'msg_*'}.json"):
            data = _read_json(path, root)
            if data:
                yield directory.name, path.stem, data, path


def _legacy_parts(storage, msg_id, timestamp):
    root = storage / "part"
    directory = root / _identifier(msg_id)
    for path in sorted(directory.glob("*.json")):
        data = _read_json(path, root)
        if data:
            yield path.stem, data, timestamp


def _paste_rows(db, tables, storage, session_id, msg_id, limit):
    rows = []
    seen = set()
    predicates = []
    args = []
    if session_id:
        predicates.append("m.session_id = ?")
        args.append(session_id)
    if msg_id:
        predicates.append("m.id = ?")
        args.append(msg_id)
    predicates = "".join(" and " + clause for clause in predicates)

    def record(stamp, sid, mid, pid, body):
        seen.add(mid)
        if isinstance(body, str) and body:
            rows.append((stamp, {"session_id": sid, "msg_id": mid, "id": pid, "text": body}))

    if "session_message" in tables:
        for mid, sid, stamp, raw in db.execute(
            "select m.id, m.session_id, m.time_created, m.data from session_message m "
            "where m.type = 'user'" + predicates +
            " order by m.time_created desc, m.seq desc limit ?", (*args, limit)
        ):
            record(stamp, sid, mid, None, _load_json(raw).get("text"))
    if {"message", "part"} <= tables:
        for mid, sid, stamp in db.execute(
            "select m.id, m.session_id, m.time_created from message m "
            "where case when json_valid(m.data) then json_extract(m.data, '$.role') = 'user' end" +
            predicates + " order by m.time_created desc, m.id desc limit ?", (*args, limit)
        ):
            if mid in seen:
                continue
            for pid, raw in db.execute(
                "select id, data from part where message_id = ? and session_id = ? "
                "order by time_created desc, id desc", (mid, sid)
            ):
                data = _load_json(raw)
                if data.get("type") == "text":
                    record(stamp, sid, mid, pid, data.get("text"))
    if msg_id and msg_id in seen:
        return rows
    for sid, mid, meta, path in _legacy_messages(storage, [session_id] if session_id else [], msg_id):
        if mid in seen or meta.get("role") != "user":
            continue
        stamp = (meta.get("time") or {}).get("created") or int(path.stat().st_mtime * 1000)
        for pid, data, _ in reversed(list(_legacy_parts(storage, mid, stamp))):
            if data.get("type") == "text":
                record(stamp, sid, mid, pid, data.get("text"))
    return rows


def paste_candidates(session_id=None, msg_id=None, limit=50):
    """Return newest user text parts in a single session or a specific message."""
    session_id, msg_id = _scope(session_id, msg_id)
    data_dir = _data_dir()
    storage = data_dir / "storage"
    with _database(data_dir) as (db, tables):
        if not session_id and not msg_id:
            sessions = _sessions(db, tables, storage, directory=os.getcwd())
            if len(sessions) != 1:
                raise ValueError("Cannot determine a unique OpenCode session. Use --session or --msg-id.")
            session_id = next(iter(sessions))
        rows = _paste_rows(db, tables, storage, session_id, msg_id, limit)
    rows.sort(key=lambda item: item[0], reverse=True)
    return [row[1] for row in rows[:limit]]


def list_pastes(session_id=None, min_lines=20):
    """List candidate metadata without exposing any submitted text."""
    if min_lines < 1:
        raise ValueError("--min-lines must be positive.")
    session_id, _ = _scope(session_id)
    data_dir = _data_dir()
    storage = data_dir / "storage"
    result = []
    with _database(data_dir) as (db, tables):
        sessions = [session_id] if session_id else _sessions(
            db, tables, storage, directory=os.getcwd()
        )
        for sid in sessions:
            rows = _paste_rows(db, tables, storage, sid, None, 50)
            for stamp, row in rows:
                lines = len(row["text"].splitlines())
                if lines >= min_lines:
                    result.append({"session_id": sid, "msg_id": row["msg_id"],
                                   "time_created": stamp, "lines": lines})
    result.sort(key=lambda row: row["time_created"], reverse=True)
    return result[:20]


def _tool_part(mid, sid, cwd, pid, data, timestamp):
    state = data.get("state")
    if data.get("type") != "tool" or not isinstance(state, dict) or state.get("status") != "completed":
        return None
    name = data.get("name") or data.get("tool")
    if name not in {"shell", "bash", "write", "edit"}:
        return None
    inp = state.get("input")
    if not isinstance(inp, dict):
        return None
    inp = {key: inp[key] for key in ("filePath", "path", "content", "edits", "oldString", "newString",
                                   "replaceAll", "command", "workdir") if key in inp}
    if "filePath" not in inp and "path" in inp:
        inp["filePath"] = inp.pop("path")
    stamp = (data.get("time") or {}).get("completed") or (state.get("time") or {}).get("end") or timestamp
    return {"id": data.get("id") or pid, "msg_id": mid, "session_id": sid, "directory": cwd,
            "type": "tool", "tool": "bash" if name == "shell" else name,
            "state": {"status": "completed", "input": inp, "time": {"end": stamp}}}


def tool_parts(session_id=None, limit_sessions=5):
    """Return completed write-related tool inputs in the selected OpenCode sessions."""
    session_id, _ = _scope(session_id)
    data_dir = _data_dir()
    storage = data_dir / "storage"
    items = []
    seen = set()
    with _database(data_dir) as (db, tables):
        if session_id:
            sessions = _sessions(db, tables, storage, session_id=session_id)
            sessions.setdefault(session_id, (None, 0))
        else:
            sessions = _sessions(db, tables, storage, directory=os.getcwd())
        for sid, (cwd, _) in sorted(sessions.items(), key=lambda item: item[1][1],
                                    reverse=True)[:limit_sessions]:

            def record(mid, pid, raw, stamp):
                part = _tool_part(mid, sid, cwd, pid, raw, stamp)
                if part:
                    key = (sid, mid, part["id"])
                    if key not in seen:
                        seen.add(key)
                        items.append(part)

            if "session_part" in tables:
                for mid, ordinal, stamp, raw in db.execute(
                    "select message_id, ordinal, time_created, data from session_part "
                    "where session_id = ? and type = 'tool' order by time_created, ordinal", (sid,)
                ):
                    record(mid, f"{mid}:{ordinal}", _load_json(raw), stamp)
            if "part" in tables:
                for mid, pid, stamp, raw in db.execute(
                    "select message_id, id, time_created, data from part where session_id = ? order by id",
                    (sid,)
                ):
                    record(mid, pid, _load_json(raw), stamp)
            for _, mid, meta, _ in _legacy_messages(storage, [sid]):
                stamp = (meta.get("time") or {}).get("created") or 0
                for pid, raw, timestamp in _legacy_parts(storage, mid, stamp):
                    record(mid, pid, raw, timestamp)
    return items
