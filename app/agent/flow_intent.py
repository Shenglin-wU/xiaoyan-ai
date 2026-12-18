"""Recognise talk about a named multi-step flow, and pull the steps out of it.

A flow is a name the owner gives to a sequence of things 小言 already knows how to
do: 「週報流程 = 讀那個資料夾的 Excel、算統計、做成表格、存到輸出夾」. Saying the name
later runs the sequence.

This module is pure and offline: it decides WHAT the user is talking about and what
the steps say. It never runs anything, never touches the database, and never decides
whether a step is allowed — each step is later handed to the one agent path, which
applies the same safety gates it applies to a typed instruction.

Deliberately not supported: branches, loops, conditions. A flow is a straight line.
Anything more would be a second execution engine wearing a different name, and the
project forbids that for good reason — a flow language grows until it can only do
what someone thought of in advance.
"""

from __future__ import annotations

import re
from typing import Any

CREATE = "create"
RUN = "run"
LIST = "list"
DELETE = "delete"

MAX_STEPS = 12
MAX_NAME = 20

_FLOW_WORD = r"(?:流程|工作流|SOP|sop)"

# 「教你一個流程叫週報」/「建立一個流程：週報」/「新增流程 週報」
_CREATE_RE = re.compile(
    r"(?:教你|建立|新增|加|做)(?:一個|個)?" + _FLOW_WORD
    + r"[，,：:\s]*(?:叫做|叫|名稱(?:是|叫)?|名字(?:是|叫)?)?\s*[「『\"']?([^，,。：:、\n「」『』\"']{1,%d})" % MAX_NAME)
# 「跑我的週報流程」/「執行週報流程」 — an explicit run verb before the name.
_RUN_VERB_RE = re.compile(
    r"(?:跑|執行|開始|走一次|走)\s*(?:我的|那個|一下|一次)?\s*[「『\"']?"
    r"([^，,。：:、\n「」『』\"']{1,%d}?)[」』\"']?\s*" % MAX_NAME + _FLOW_WORD)
# 「週報流程」 on its own is also a run — but ONLY on its own. Without the anchors this
# matched 「在流程測試區建一個 today.txt」, read 「在」 as the flow name, and a flow step
# was answered by the flow skill instead of being carried out.
_RUN_BARE_RE = re.compile(
    r"^\s*[「『\"']?([^，,。：:、\n「」『』\"']{1,%d}?)[」』\"']?\s*" % MAX_NAME
    + _FLOW_WORD + r"\s*[!！。.?？]?\s*$")
# A verb or a filler word is not a name. 「跑流程」 names nothing; it asks which one.
_NOT_A_NAME = {"跑", "執行", "開始", "走", "做", "這個", "那個", "一個", "個", "在", "的",
               "我", "我的", "幫我", "把", "用", "去", "要", "來", "新", "建"}
_LIST_RE = re.compile(r"(?:有哪些|有什麼|列出|看一下|查一下|所有的?|全部的?)\s*(?:我的)?\s*" + _FLOW_WORD)
_DELETE_RE = re.compile(
    r"(?:刪(?:掉|除)?|移除|拿掉|取消|不要了?)\s*[「『\"']?([^，,。：:、\n「」『』\"']{0,%d})[」』\"']?\s*"
    % MAX_NAME + _FLOW_WORD
    + r"|[「『\"']?([^，,。：:、\n「」『』\"']{1,%d})[」』\"']?\s*" % MAX_NAME + _FLOW_WORD
    + r"\s*(?:不用了?|不要了?|刪(?:掉|除)?|移除)")

# How the steps are written out. Numbered lists and 第N步 are explicit; newlines and
# 先/再/然後 are how people actually talk.
_NUMBERED = re.compile(
    r"(?:^|\n|[，,、;；]|(?<=\s))\s*"
    r"(?:第\s*[0-9１-９一二三四五六七八九十]+\s*步[，,、:：]?"        # 第一步 / 第2步、
    r"|[0-9１-９]{1,2}\s*[、\)）]"                                  # 1、 2) 3）
    r"|[0-9１-９]{1,2}\s*[.](?=\s)"                                 # "1. " but not 2026.09
    r"|[①②③④⑤⑥⑦⑧⑨])\s*")
_CONNECTOR = re.compile(r"[，,、;；]?\s*(?:然後再|然後|接著再|接著|再來|再|之後|最後|完了?之後)\s*")
_STEP_LEAD_IN = re.compile(r"(?:步驟|流程內容|內容|做法)?\s*(?:是|如下|包含|包括)?\s*[：:]\s*")
_FIRST_STEP = re.compile(r"^\s*(?:先|首先|一開始)\s*")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip(" 　\t，,。；;、")).strip()


def _split_steps(body: str) -> list[str]:
    """Turn the part after the name into an ordered list of step instructions."""
    body = (body or "").strip()
    if not body:
        return []
    body = _STEP_LEAD_IN.sub("", body, count=1)
    parts: list[str]
    if _NUMBERED.search(body):
        parts = _NUMBERED.split(body)
    elif "\n" in body:
        parts = body.split("\n")
    else:
        parts = _CONNECTOR.split(body)
    steps = []
    for part in parts:
        # Clean first: a part often arrives as 「，先看今天天氣」, and stripping the lead
        # word before the punctuation leaves 「先」 sitting in the saved step.
        step = _clean(_FIRST_STEP.sub("", _clean(part)))
        if step:
            steps.append(step)
    return steps[:MAX_STEPS]


def _name_and_body(message: str, match: re.Match) -> tuple[str, str]:
    name = _clean(match.group(1) or "")
    body = message[match.end():]
    # 「叫週報，步驟是…」 - the name ends at the first separator, the rest is the body.
    return name, body


def classify(message: str) -> dict[str, Any]:
    """What is this message asking about flows? Returns {kind, name, steps, reason}.

    kind is one of create / run / list / delete, or "" when the message is not about
    a flow at all. A create with fewer than two steps is NOT a flow — it is a single
    instruction, and saying so is more useful than storing a one-step ceremony.
    """
    text = (message or "").strip()
    empty = {"kind": "", "name": "", "steps": [], "reason": ""}
    if not text or not re.search(_FLOW_WORD, text):
        return empty

    create = _CREATE_RE.search(text)
    if create:
        name, body = _name_and_body(text, create)
        steps = _split_steps(body)
        if not name:
            return {**empty, "kind": CREATE, "reason": "missing_name"}
        if len(steps) < 2:
            return {**empty, "kind": CREATE, "name": name, "steps": steps,
                    "reason": "needs_at_least_two_steps"}
        return {"kind": CREATE, "name": name, "steps": steps, "reason": ""}

    if _LIST_RE.search(text):
        return {**empty, "kind": LIST}

    delete = _DELETE_RE.search(text)
    if delete:
        name = _clean(delete.group(1) or delete.group(2) or "")
        if name in _NOT_A_NAME:
            name = ""
        return {**empty, "kind": DELETE, "name": name,
                "reason": "" if name else "missing_name"}

    run = _RUN_VERB_RE.search(text) or _RUN_BARE_RE.match(text)
    if run:
        name = _clean(run.group(1) or "")
        if name and name not in _NOT_A_NAME:
            return {**empty, "kind": RUN, "name": name}
        return {**empty, "kind": RUN, "reason": "missing_name"}

    return empty


def names_a_flow(message: str) -> bool:
    """Cheap precondition: is this message about flows at all?"""
    return bool(classify(message).get("kind"))
