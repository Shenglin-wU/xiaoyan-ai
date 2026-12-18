"""Files the user attached to a message: material to look at, never a command.

The web composer and the orb's 圈選問 both append a note naming the uploaded
files and their paths. That note mentions 圖片 and 畫面, so 「你看到什麼」 + a
circled screen area was taken for an image-GENERATION request and answered with
a new picture named after the upload. A turn that carries attachments goes to the
agent loop, which reads them with its tools.
"""
from __future__ import annotations

import re

_NOTE_RE = re.compile(
    r"\n*（我(?:上傳|圈選)了以下(?:檔案|畫面)[^\n]*\n(?P<lines>(?:- .*\n?)+)）\s*$")
_LINE_RE = re.compile(r"^- (?P<name>.*?)（(?P<kind>圖片|檔案)，路徑：(?P<path>.+)）\s*$")


def split(message: str) -> tuple[str, list[dict]]:
    """(what the user said, [{name, kind, path}]) - the note removed from the text."""
    text = message or ""
    m = _NOTE_RE.search(text)
    if not m:
        return text, []
    files = []
    for line in m.group("lines").splitlines():
        lm = _LINE_RE.match(line.strip())
        if lm:
            files.append({"name": lm.group("name"), "path": lm.group("path"),
                          "kind": "image" if lm.group("kind") == "圖片" else "file"})
    return text[: m.start()].rstrip(), files


def has(message: str) -> bool:
    return bool(split(message)[1])


def loop_note(message: str) -> str:
    """What the agent loop is told about the attachments."""
    _said, files = split(message)
    if not files:
        return ""
    lines = [f"- {f['name']}（{'圖片' if f['kind'] == 'image' else '檔案'}）：{f['path']}" for f in files]
    return ("使用者這句附上了自己的檔案，是要你看的材料，不是要你產生新檔案：\n" + "\n".join(lines)
            + "\n先用工具讀取（圖片用 read_image，文件用 file_read_document），再依他說的話回答；"
              "不要另外生成圖片，也不要把附件當成你做好的成品交回去。"
              # A user asked about 民生路 first, then gave the 中正路 survey sheet and asked
              # for its selling points - written from 民生路 (2026-11-09).
              "這些檔案就是這次要處理的對象：裡面的地址、物件、人名以檔案為準，"
              "不要沿用前面對話提過的地點或物件。")
