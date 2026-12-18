"""語音多段指令合併:句尾像「…然後 / …幫我」代表還沒講完 → 先別送,等後面那段一起,
避免「開啟X(停頓)然後開啟Y」被切成兩段、第二段被當插話打斷第一段。"""
from __future__ import annotations

import queue
import time

from app.orb import voice_native as V


def test_unfinished_detects_continuation():
    assert V._unfinished("開啟測試聯絡人然後") is True
    assert V._unfinished("幫我") is True
    assert V._unfinished("開檔案，") is True
    assert V._unfinished("查一下台北天氣接著") is True
    # 完整的話 → 不算未完成
    assert V._unfinished("查台北天氣") is False
    assert V._unfinished("開啟 LINE") is False
    assert V._unfinished("查天氣。") is False      # 句號結尾 = 完整
    assert V._unfinished("") is False


def _nv(tmp_path, sink):
    return V.NativeVoice(model_dir=str(tmp_path), ca_cert="",
                         on_text=sink.append, get_name=lambda: "小言",
                         on_status=lambda *a: None, on_active=lambda *a: None)


def test_holds_unfinished_then_dispatches_combined(tmp_path):
    sent = []
    nv = _nv(tmp_path, sent)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    # 第一段(未完成,句尾「然後」)已過安靜門檻、仍在合併上限內 → 不送
    nv._pending = ["開啟測試聯絡人然後"]
    nv._pending_first_t = time.time()
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()
    assert sent == [] and nv._pending == ["開啟測試聯絡人然後"]   # 還在等後面那段
    # 使用者把後半段講完(完整) → 合成一句送出
    nv._pending.append("開啟測試聯絡人對話框")
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()
    assert len(sent) == 1 and "開啟測試聯絡人然後" in sent[0] and "對話框" in sent[0]


def test_complete_command_dispatches_immediately(tmp_path):
    sent = []
    nv = _nv(tmp_path, sent)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    nv._pending = ["查台北天氣"]                 # 完整、沒有連接詞尾 → 到門檻就送
    nv._pending_first_t = time.time()
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()
    assert sent == ["查台北天氣"]


def test_merge_cap_forces_dispatch(tmp_path):
    sent = []
    nv = _nv(tmp_path, sent)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    nv._pending = ["一直講然後"]                 # 未完成,但已超過合併上限 → 還是送出,不無限等
    nv._pending_first_t = time.time() - (max(V.MERGE_MAX_S, V.UNFINISHED_MERGE_MAX_S) + 1)
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()
    assert sent == ["一直講然後"]


def test_dedup_same_utterance_sent_once(tmp_path):
    """同一句在去重窗內重覆(慢→又講一次)只送一次 → 不會兩行一樣、不會重跑打斷。"""
    sent = []
    nv = _nv(tmp_path, sent)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    def _fire(txt):
        nv._pending = [txt]
        nv._pending_first_t = time.time()
        nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)
        nv._maybe_dispatch_pending()
    _fire("幫我打開LINE")
    _fire("幫我打開LINE")     # 立刻重覆 → 被去重
    _fire("幫我打開LINE")
    assert sent == ["幫我打開LINE"]          # 只送一次
    # 不同的話仍會送
    _fire("查天氣")
    assert sent == ["幫我打開LINE", "查天氣"]


def test_overlapping_stt_chunks_are_collapsed_before_dispatch(tmp_path):
    sent = []
    nv = _nv(tmp_path, sent)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    nv._pending = ["然後打開FB", "打開FB"]
    nv._pending_first_t = time.time()
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)

    nv._maybe_dispatch_pending()

    assert sent == ["打開FB"]
