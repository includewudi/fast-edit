"""
Recover file content from OpenCode session storage.

Scans session message parts to find the last write operation targeting a file,
extracts the content, and optionally writes it to disk.

Supported write patterns:
    1. bash: cat > FILE << 'MARKER' ... MARKER
    2. bash: fast_edit.py (paste/write/replace/generate)
    3. edit tool: {"filePath": "...", "edits": [...]}
    4. write tool: {"filePath": "...", "content": "..."}
"""
import os
import json
import re
from datetime import datetime

from edit import save_content
from opencode_storage import tool_parts


def _extract_bash_cat_target(cmd):
    """Extract target filepath from: cat > /path/to/file << 'MARKER'"""
    m = re.search(r"cat\s*>\s*(['\"]?)([^\s'\"]+)\1\s*<<", cmd)
    return m.group(2) if m else None


def _extract_bash_cat_content(cmd):
    """Extract heredoc content from: cat > FILE << 'MARKER'\ncontent\nMARKER"""
    # Quoted marker: << 'EOF' or << "EOF"
    m = re.search(r"<<\s*['\"]([\w]+)['\"]\s*\n(.*?)\n\1(?=\s*\n|\s*$)", cmd, re.DOTALL)
    if m:
        return m.group(2)
    # Unquoted marker: << EOF
    m = re.search(r"<<\s*([\w]+)\s*\n(.*?)\n\1(?=\s*\n|\s*$)", cmd, re.DOTALL)
    return m.group(2) if m else None


def _extract_fe_target(cmd):
    """Extract target filepath from fast_edit.py commands."""
    # fast-paste FILE, fast-replace FILE START END CONTENT
    # Handles: python3 "path/fast_edit.py" fast-paste "FILE" --stdin
    #          fe fast-paste FILE --stdin
    m = re.search(
        r"(?:fast_edit\.py|\bfe\b)['\"]?\s+(?:fast-)?(?:paste|replace|write)\s+"
        r"['\"]?([^\s'\"]+)",
        cmd
    )
    if m:
        return m.group(1)
    # generate -o FILE
    if 'generate' in cmd:
        m = re.search(r"-o\s+['\"]?([^\s'\"]+)", cmd)
        return m.group(1) if m else None
    return None


def _path_matches(target, candidate, directory):
    if not isinstance(candidate, str) or not candidate:
        return False
    if os.path.basename(target) == target:
        return target == os.path.basename(candidate)
    absolute = os.path.abspath(os.path.join(directory or os.getcwd(), os.path.expanduser(candidate)))
    return os.path.abspath(os.path.expanduser(target)) == absolute


def _scan_tools(parts, target_file):
    results = []
    for part in parts:
        msg_id = part["msg_id"]
        tool = part["tool"]
        state = part["state"]
        inp = state["input"]
        ts = state["time"]["end"]
        directory = part["directory"]
        entry = None

        if tool == "bash":
            cmd = inp.get("command", "")
            if not isinstance(cmd, str):
                continue
            workdir = inp.get("workdir")
            if isinstance(workdir, str):
                directory = os.path.join(directory or os.getcwd(), workdir)

            # Pattern 1: cat > FILE << MARKER
            cat_target = _extract_bash_cat_target(cmd)
            if cat_target:
                if target_file is None or _path_matches(target_file, cat_target, directory):
                    content = _extract_bash_cat_content(cmd)
                    entry = {
                        "msg_id": msg_id,
                        "part_id": part.get("id", ""),
                        "tool": "bash/cat",
                        "target_file": cat_target,
                        "content": content,
                        "content_preview": (content or "")[:80],
                        "content_len": len(content or ""),
                        "timestamp": ts,
                    }

            # Pattern 2: fast_edit.py paste/write/replace/generate
            if not entry:
                fe_target = _extract_fe_target(cmd)
                if fe_target:
                    if target_file is None or _path_matches(target_file, fe_target, directory):
                        content = cmd
                        entry = {
                            "msg_id": msg_id,
                            "part_id": part.get("id", ""),
                            "tool": "bash/fast-edit",
                            "target_file": fe_target,
                            "content": content,
                            "content_preview": (content or "")[:80],
                            "content_len": len(content or ""),
                            "timestamp": ts,
                        }

        elif tool == "edit":
            fp = inp.get("filePath", "")
            if fp and (target_file is None or _path_matches(target_file, fp, directory)):
                edits = inp.get("edits") or [{"text": inp.get("newString", "")}]
                texts = []
                for e in edits:
                    if isinstance(e, str):
                        if e:
                            texts.append(e)
                        continue
                    if not isinstance(e, dict):
                        continue
                    t = e.get("text", e.get("new_text", ""))
                    if isinstance(t, list):
                        t = "\n".join(t)
                    if isinstance(t, str) and t:
                        texts.append(t)
                combined = "\n".join(texts)
                entry = {
                    "msg_id": msg_id,
                    "part_id": part.get("id", ""),
                    "tool": "edit",
                    "target_file": fp,
                    "content": json.dumps(inp, ensure_ascii=False),
                    "content_preview": combined[:80],
                    "content_len": len(combined),
                    "timestamp": ts,
                }

        elif tool == "write":
            fp = inp.get("filePath", "")
            content = inp.get("content")
            if isinstance(content, str) and _path_matches(target_file, fp, directory):
                entry = {
                    "msg_id": msg_id,
                    "part_id": part.get("id", ""),
                    "tool": "write",
                    "target_file": fp,
                    "content": content,
                    "content_preview": content[:80],
                    "content_len": len(content),
                    "timestamp": ts,
                }

        if entry:
            entry["session_id"] = part["session_id"]
            results.append(entry)

    return results


def recover(target_file, session_id=None, nth=1, output=None, list_only=False):
    """
    Recover the last write to a file from session storage.

    Args:
        target_file: File path (or basename) to search for.
        session_id: Specific session to search. None = a known current session or recent sessions for cwd.
        nth: Which occurrence to recover (1=most recent, 2=second most recent).
        output: Output file path. None = write to target_file.
        list_only: If True, just list matching writes without recovering.

    Returns:
        JSON result dict.
    """
    if nth < 1:
        raise ValueError("--nth must be positive.")
    all_results = _scan_tools(tool_parts(session_id=session_id), target_file)

    # Sort by timestamp descending (most recent first)
    all_results.sort(key=lambda r: r.get("timestamp", 0), reverse=True)

    if not all_results:
        return {
            "status": "error",
            "message": f"No writes found for '{target_file}' in the selected OpenCode sessions. Check --session."
        }

    if list_only:
        entries = []
        for i, r in enumerate(all_results[:20], 1):
            ts = r.get("timestamp", 0)
            time_str = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M:%S") if ts else "?"
            entries.append({
                "nth": i,
                "session": r["session_id"],
                "tool": r["tool"],
                "target": r["target_file"],
                "content_len": r["content_len"],
                "preview": r["content_preview"],
                "time": time_str,
            })
        return {
            "status": "ok",
            "matches": len(all_results),
            "showing": len(entries),
            "entries": entries,
        }

    # Recover the nth occurrence
    if nth > len(all_results):
        return {
            "status": "error",
            "message": f"Only {len(all_results)} writes found, but --nth {nth} requested."
        }

    target_entry = all_results[nth - 1]
    content = target_entry.get("content")

    if content is None:
        return {
            "status": "error",
            "message": (
                f"Found write (tool={target_entry['tool']}) but could not extract content. "
                f"Part: {target_entry['part_id']}"
            ),
        }

    # For bash/fast-edit, content is command text — show it, don't write
    if target_entry["tool"] == "bash/fast-edit":
        return {
            "status": "ok",
            "mode": "command-ref",
            "message": (
                "Found fast-edit command. Content is the bash command (not full file). "
                "Use this as reference to replay the operation."
            ),
            "target_file": target_entry["target_file"],
            "command": content,
            "time": datetime.fromtimestamp(
                target_entry["timestamp"] / 1000
            ).strftime("%Y-%m-%d %H:%M:%S"),
        }

    # For edit tool, content is the full JSON input — show it, don't write
    if target_entry["tool"] == "edit":
        return {
            "status": "ok",
            "mode": "edit-replay",
            "message": (
                "Found edit tool call. Content is the edit spec (not full file). "
                "Use this to replay the edits."
            ),
            "target_file": target_entry["target_file"],
            "edit_spec": json.loads(content),
            "time": datetime.fromtimestamp(
                target_entry["timestamp"] / 1000
            ).strftime("%Y-%m-%d %H:%M:%S"),
        }

    # Write content to file
    out_path = os.path.expanduser(output or target_file)
    save_content(out_path, content)
    lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)

    return {
        "status": "ok",
        "recovered_from": {
            "session": target_entry["session_id"],
            "tool": target_entry["tool"],
            "original_target": target_entry["target_file"],
            "time": datetime.fromtimestamp(
                target_entry["timestamp"] / 1000
            ).strftime("%Y-%m-%d %H:%M:%S"),
        },
        "output": os.path.abspath(out_path),
        "lines": lines,
        "bytes": len(content.encode("utf-8")),
    }
