"""Markdown subset <-> Atlassian Document Format, for ticket descriptions.

Written: #-headings, paragraphs, "- " bullets, "- [ ]" / "- [x]" checkboxes, `code`, **bold**.
Read back as the same subset; unknown nodes degrade to their text.
"""
import itertools
import re

_INLINE = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_TASK = re.compile(r"^[-*]\s+\[([ xX])\]\s+(.*)$")
_BULLET = re.compile(r"^[-*]\s+(.*)$")


def _inline(text):
    nodes = []
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("`"):
            nodes.append({"type": "text", "text": part[1:-1], "marks": [{"type": "code"}]})
        elif part.startswith("**"):
            nodes.append({"type": "text", "text": part[2:-2], "marks": [{"type": "strong"}]})
        else:
            nodes.append({"type": "text", "text": part})
    return nodes


def from_markdown(md):
    content, para, current = [], [], None
    ids = itertools.count(1)

    def flush():
        if para:
            content.append({"type": "paragraph", "content": _inline(" ".join(para))})
            para.clear()

    def open_list(kind):
        nonlocal current
        if current is None or current["type"] != kind:
            current = {"type": kind, "content": []}
            if kind == "taskList":
                current["attrs"] = {"localId": f"tasklist-{next(ids)}"}
            content.append(current)
        return current["content"]

    for raw in md.splitlines():
        line = raw.strip()
        heading, task, bullet = _HEADING.match(line), _TASK.match(line), _BULLET.match(line)
        if not line:
            flush()
            current = None
        elif heading:
            flush()
            current = None
            content.append({"type": "heading", "attrs": {"level": len(heading.group(1))},
                            "content": _inline(heading.group(2))})
        elif task:
            flush()
            open_list("taskList").append({
                "type": "taskItem",
                "attrs": {"localId": f"task-{next(ids)}", "state": "TODO" if task.group(1) == " " else "DONE"},
                "content": _inline(task.group(2))})
        elif bullet:
            flush()
            open_list("bulletList").append({
                "type": "listItem", "content": [{"type": "paragraph", "content": _inline(bullet.group(1))}]})
        else:
            current = None
            para.append(line)
    flush()
    return {"type": "doc", "version": 1, "content": content}


BLOCKS = ("paragraph", "heading", "codeBlock", "listItem", "taskItem", "bulletList", "orderedList", "taskList",
          "tableRow", "tableCell", "tableHeader")   # inside another node, each starts its own line


def _text(nodes):
    out = []
    for n in nodes or []:
        if n.get("type") in BLOCKS and out and not out[-1].endswith("\n"):
            out.append("\n")
        if n.get("type") == "text":
            code = any(m.get("type") == "code" for m in n.get("marks", []))
            out.append(f"`{n['text']}`" if code else n["text"])
        elif n.get("type") == "hardBreak":
            out.append("\n")
        elif n.get("type") in ("mention", "emoji"):
            out.append(n.get("attrs", {}).get("text", ""))
        elif n.get("type") == "inlineCard":   # a pasted link
            out.append(n.get("attrs", {}).get("url", ""))
        else:
            out.append(_text(n.get("content")))
    return "".join(out)


def to_text(doc):
    if not doc:
        return ""
    lines = []
    for node in doc.get("content", []):
        kind = node.get("type")
        if kind == "heading":
            lines.append("#" * node.get("attrs", {}).get("level", 2) + " " + _text(node.get("content")))
        elif kind == "taskList":
            for item in node.get("content", []):
                mark = "x" if item.get("attrs", {}).get("state") == "DONE" else " "
                lines.append(f"- [{mark}] {_text(item.get('content'))}")
        elif kind in ("bulletList", "orderedList"):
            lines.extend(f"- {_text(item.get('content'))}" for item in node.get("content", []))
        else:
            lines.append(_text(node.get("content")))
    return "\n".join(lines)
