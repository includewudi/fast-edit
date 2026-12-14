"""Save submitted OpenCode user text to a file."""
import os
import re
from edit import save_content
from opencode_storage import list_pastes, paste_candidates


DEFAULT_MIN_LINES = 20


def _extract_pasted_content(text):
    """Heuristic extraction: [Pasted ~N lines] marker > fenced code blocks > raw text."""
    # [Pasted ~N lines] marker from OpenCode's paste detection
    marker_match = re.search(r'\[Pasted\s+~?\d+\s+lines?\]', text)
    if marker_match:
        pasted = text[marker_match.end():].strip()
        return pasted

    code_pattern = r"```[\w]*\n?([\s\S]*?)```"
    blocks = re.findall(code_pattern, text)
    if blocks:
        return max(blocks, key=len)

    structural = _extract_structural_content(text)
    if structural is not None:
        return structural

    return text


def _extract_structural_content(text):
    """Detect and extract JSON/XML/array content from mixed text.

    JSON/array: bracket depth tracking for { } [ ].
    XML: first-last matching tag (e.g. <root>...</root>).
    Returns the largest region if it covers >= 80% of total lines.
    """
    lines = text.splitlines()
    if not lines:
        return None

    OPENERS = {'{': '}', '[': ']'}
    best = None

    scan_from = 0
    while scan_from < len(lines):
        start_idx = None
        opener_char = None
        for i in range(scan_from, len(lines)):
            stripped = lines[i].lstrip()
            if stripped and stripped[0] in OPENERS:
                start_idx = i
                opener_char = stripped[0]
                break

        if start_idx is None or opener_char is None:
            break

        closer_char = OPENERS[opener_char]
        depth = 0
        end_idx = None
        in_string = False
        escape_next = False

        for i in range(start_idx, len(lines)):
            for ch in lines[i]:
                if escape_next:
                    escape_next = False
                    continue
                if ch == '\\' and in_string:
                    escape_next = True
                    continue
                if ch == '"' and not escape_next:
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if ch == opener_char:
                    depth += 1
                elif ch == closer_char:
                    depth -= 1
                    if depth == 0:
                        end_idx = i
                        break
            if end_idx is not None:
                break

        if end_idx is None:
            break

        span = end_idx - start_idx + 1
        if best is None or span > best[0]:
            best = (span, start_idx, end_idx)

        scan_from = end_idx + 1

    xml = _find_xml_region(lines)
    if xml is not None:
        if best is None or xml[0] > best[0]:
            best = xml

    if best is None:
        return None

    span, start_idx, end_idx = best
    total_lines = len(lines)
    if total_lines > 0 and span / total_lines < 0.8:
        return None

    return "\n".join(lines[start_idx:end_idx + 1])


def _find_xml_region(lines):
    xml_open = re.compile(r'^\s*<([a-zA-Z][\w.:_-]*)[\s>]')
    start_idx = None
    tag_name = None

    for i, line in enumerate(lines):
        m = xml_open.match(line)
        if m:
            start_idx = i
            tag_name = m.group(1)
            break

    if start_idx is None or tag_name is None:
        return None

    close_pat = re.compile(r'</\s*' + re.escape(tag_name) + r'\s*>')
    end_idx = None
    for i in range(len(lines) - 1, start_idx - 1, -1):
        if close_pat.search(lines[i]):
            end_idx = i
            break

    if end_idx is None or end_idx == start_idx:
        return None

    span = end_idx - start_idx + 1
    return (span, start_idx, end_idx)


def extract_code_blocks(text):
    pattern = r"```[\w]*\n?([\s\S]*?)```"
    blocks = re.findall(pattern, text)
    if blocks:
        return "\n".join(blocks)
    return text


def find_large_paste(min_lines=DEFAULT_MIN_LINES, msg_id=None, nth=1, session_id=None, raw=False):
    """Find a qualifying paste from the selected OpenCode user messages."""
    if min_lines < 1 or nth < 1:
        raise ValueError("--min-lines and --nth must be positive.")
    matching = 0
    for part in paste_candidates(session_id=session_id, msg_id=msg_id):
        content = part["text"] if raw else _extract_pasted_content(part["text"])
        lines = len(content.splitlines())
        if lines < min_lines:
            continue
        matching += 1
        if matching == nth:
            return {
                "text": content,
                "session_id": part["session_id"],
                "msg_id": part["msg_id"],
                "part_id": part["id"],
                "lines": lines,
                "bytes": len(content.encode("utf-8")),
            }
    raise ValueError(
        f"Found {matching} submitted paste(s) with at least {min_lines} lines, "
        f"but --nth {nth} was requested. Use paste --stdin for unsubmitted text."
    )


def list_pasted(session_id=None, min_lines=DEFAULT_MIN_LINES):
    entries = list_pastes(session_id, min_lines)
    return {"status": "ok", "entries": entries}


def save_pasted(filepath, min_lines=DEFAULT_MIN_LINES, msg_id=None,
                extract=False, nth=1, session_id=None, raw=False):
    """Save the matching OpenCode user text to the requested file."""
    if raw and extract:
        raise ValueError("--raw and --extract cannot be used together.")
    result = find_large_paste(min_lines, msg_id, nth, session_id, raw=raw)
    content = extract_code_blocks(result["text"]) if extract else result["text"]
    save_content(filepath, content)
    return {
        "status": "ok",
        "file": os.path.abspath(filepath),
        "lines": len(content.splitlines()),
        "bytes": len(content.encode("utf-8")),
        "session_id": result["session_id"],
        "msg_id": result["msg_id"],
        "part_id": result["part_id"],
    }
