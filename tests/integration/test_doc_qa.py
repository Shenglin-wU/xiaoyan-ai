"""docs_index / docs_search on real files: a folder of the owner's own documents is
indexed, a question finds the passage with its file (and page / sheet), a changed file
is read again, a deleted one leaves the index, and a folder can be forgotten."""

from __future__ import annotations

import os
import time

import openpyxl

from app.agent import executor
from app.db import database
from app.tools import manifest
from tests.integration.test_documents_tool import _make_docx, _make_pdf


def _run(name, args):
    return executor.run_tool(name, args, confirmed=False)


def test_index_and_answer_from_the_owner_s_documents(tmp_path):
    database.add_workspace("doc_qa_ws", str(tmp_path), "output")
    home = tmp_path / "家裡的文件"
    (home / "合約").mkdir(parents=True)
    _make_docx(home / "合約" / "租賃契約.docx",
               ["房屋租賃契約書", "出租人：王大明，承租人：林小美。",
                "租賃期間自民國114年3月1日起至民國116年2月28日止，共二年。",
                "每月租金新台幣一萬八千元，於每月五日前匯款。"])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "電費"
    ws.append(["月份", "金額", "備註"])
    for month, amount in (("1月", 1830), ("2月", 1620), ("3月", 1544)):
        ws.append([month, amount, "台電"])
    wb.save(home / "家用帳.xlsx")
    _make_pdf(home / "policy.pdf", "Claims hotline 0800-123-456 for insurance policy A77")
    (home / "備忘.txt").write_text("瓦斯安檢約在十月二十五日下午兩點。", encoding="utf-8")

    built = _run("docs_index", {"folder": str(home)})
    assert built.success and built.verified, built.error_message
    assert built.data["files"] == 4 and built.data["added"] == 4

    lease = _run("docs_search", {"folder": str(home), "question": "我的租約什麼時候到期？",
                                 "terms": ["租約", "到期", "租賃期間", "止", "屆滿"]})
    assert lease.success and lease.verified
    top = lease.data["passages"][0]
    assert top["file"] == "租賃契約.docx" and "116年2月28日" in top["text"]
    assert "租賃契約.docx" in lease.summary

    power = _run("docs_search", {"folder": str(home), "terms": ["電費", "金額", "台電"]})
    assert power.data["passages"][0]["file"] == "家用帳.xlsx"
    assert power.data["passages"][0]["where"] == "" or "電費" in power.data["passages"][0]["where"]
    assert "月份 | 金額" in power.data["passages"][0]["text"]       # the header rides along

    hotline = _run("docs_search", {"terms": ["hotline", "claims", "理賠"]})   # every indexed folder
    assert hotline.data["passages"][0]["file"] == "policy.pdf"
    assert hotline.data["passages"][0]["where"] == "第 1 頁"

    nothing = _run("docs_search", {"folder": str(home), "terms": ["遊艇", "直升機"]})
    assert nothing.success and not nothing.verified and "沒有找到" in nothing.summary

    # A changed file is read again, a deleted one leaves the index.
    time.sleep(1.1)
    (home / "備忘.txt").write_text("瓦斯安檢改到十一月三日上午十點。", encoding="utf-8")
    os.remove(home / "policy.pdf")
    again = _run("docs_index", {"folder": str(home)})
    assert again.data["updated"] == 1 and again.data["removed"] == 1 and again.data["unchanged"] == 2
    gas = _run("docs_search", {"folder": str(home), "terms": ["瓦斯", "安檢"]})
    assert "十一月三日" in gas.data["passages"][0]["text"]

    gone = _run("docs_index", {"folder": str(home), "forget": True})
    assert gone.success and gone.data["forgotten"] == 3
    after = _run("docs_search", {"folder": "", "terms": ["瓦斯"]})
    assert not after.data.get("passages") if after.success else after.error_type == "nothing_indexed"

    manifest.record([{"tool_name": t, "test_name": "test_index_and_answer_from_the_owner_s_documents",
                      "passed": True} for t in ("docs_index", "docs_search")])


def test_a_protected_folder_is_not_indexed():
    appdata = os.path.expandvars(r"%LOCALAPPDATA%")
    r = _run("docs_index", {"folder": appdata})
    assert not r.success and r.error_type != "not_found"
