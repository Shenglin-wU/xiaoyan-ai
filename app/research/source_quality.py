"""Pages not worth reading or citing: content farms and spam.

Seen in replies on 2026-10-25: 「這週油價」 cited 「每日大賽 - 實時吃瓜爆料平臺 | 黑料每日
更新」, a beef-stew answer cited kknews.cc, GetIt01 and 2000FUN論壇. A content farm
rewrites other pages without a date or an author; citing one claims support the answer
does not have. Search results put these last (and drop them when enough else answered),
and the reply's source list leaves them out.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

_FARM_HOSTS = (
    "kknews.cc", "ppfocus.com", "read01.com", "bomb01.com", "2000fun.com", "getit01.com",
    "twgreatdaily.com", "nooho.net", "toutiao.com", "baijiahao.baidu.com", "inewsdb.com",
    "lucaxaco", "itw01.com", "pttweb.cc",
)
_SPAM_TITLE_RE = re.compile(r"吃瓜|黑料|爆料平[臺台]|網紅翻車|娛樂城|百家樂|博弈|老虎機|成人影|色情")


def low_quality(url: str = "", title: str = "") -> bool:
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except Exception:  # noqa: BLE001
        host = ""
    if host and any(host == h or host.endswith("." + h) or h in host for h in _FARM_HOSTS):
        return True
    return bool(_SPAM_TITLE_RE.search(title or ""))
