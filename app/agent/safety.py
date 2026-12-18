"""Local SafetyPolicy — the safety white-wall. Decided locally, never by the LLM.

Two layers:

1. classify_risk(action, target, count, reversibility) — the explicit risk
   classifier. Returns {risk, confirmation_required, reason, reversible}. Risk
   tiers: low (run) / medium (confirm) / high (confirm) / blocked (never).

2. evaluate(tool_name, params, ...) — the per-call gate the executor/loop use.
   Maps a tool to its action, canonicalizes any path, enforces the forbidden-path
   white-wall (system dirs, 小言's own code + data, secrets, .git/.ssh/.env, DB,
   browser profile), the authorized-workspace read boundary, and the
   bulk/overwrite/recycle confirmation rules. Returns
   {allow, risk, requires_confirmation, reason}.

Permanent deletion is NEVER executable by the LLM (no permanent-delete tool is
exposed; classify_risk returns "blocked" for it). The only removal path is the
recycle bin, which always requires confirmation. Site/app agnostic.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Optional

from app import paths

# How many targets in one call before it counts as a bulk operation (confirm).
BULK_THRESHOLD = 10

# --- tool -> action mapping (so risk is classified by what the action DOES) ---
_TOOL_ACTION = {
    # reads (low, reversible)
    "file_list": "read", "file_read": "read", "file_get_info": "read",
    "file_read_document": "read", "file_search": "read", "clipboard_read": "read",
    "file_find_duplicates": "read",  # compares contents, deletes nothing
    # Waits for the browser to finish saving something, then reports the file.
    "file_wait_for_download": "read",
    "desktop_get_active_window": "read", "desktop_list_windows": "read",
    "desktop_snapshot": "read", "desktop_screenshot": "read", "desktop_look": "read",
    "browser_snapshot": "read", "browser_get_url": "read",
    "web_fetch": "read",  # read a PUBLIC page's text as data (HTTP, SSRF-guarded)
    # Pure analysis: the parameter is content to EXAMINE, not an instruction to carry
    # out. Without this the keyword scan reads the material itself — a scam SMS pasted
    # in for checking contains 分期付款, so 「這是詐騙嗎」 stopped to ask permission
    # before it could look, which is the one moment a person cannot afford a detour.
    # Data is not a command; a tool that only reads and reports cannot act on it.
    "request_tools": "read",  # asks the loop for a tool family; changes nothing
    "check_scam_signals": "read", "data_analyze": "read", "calendar_info": "read", "today_briefing": "read", "recall_conversation": "read",
    "income_tax_estimate": "read",
    # Its own microphone / spoken-reply switch, the same toggle as the orb menu.
    "voice_switch": "press_key",
    # Clears this conversation from the panel and the model's context; deletes nothing
    # (the messages and logs stay, recall finds them, `undo` brings them back).
    "conversation_start_fresh": "create",
    # Looks at a video; and writes a NEW mp4 next to nothing it replaces.
    "video_find": "read", "video_info": "read", "video_transcript": "read", "video_timeline": "read",
    "video_edit": "create", "create_video": "create", "video_produce": "create", "video_translate": "create", "video_download": "create",
    "video_habits": "read",
    # Pictures made clearer / enlarged / traced: a NEW file beside the original.
    "image_enhance": "create", "image_vectorize": "create", "image_ai_enhance": "create",
    "print_size_check": "read", "image_ai_engine_status": "read",
    # Downloads ~1 GB and installs an engine: asked first.
    "image_ai_engine_install": "install_engine",
    # Downloads the offline voice model (167 MB): asked first, like the picture engine.
    "offline_voice_install": "install_engine", "offline_voice_status": "read",
    "cutout_engine_install": "install_engine", "cutout_engine_status": "read",
    # The owner's own free stock-footage key, read from the clipboard on their request.
    "stock_footage_key": "write",
    # Looks a program up in winget and on this machine; installing one always asks.
    "app_find": "read", "app_install": "install_app",
    # The owner's calendar: adding and reading are everyday; taking an event off asks.
    "calendar_add_event": "create", "calendar_list_events": "read", "calendar_export": "create",
    "calendar_remove_event": "remove_event", "calendar_update_event": "write",
    # New pictures (drawn, or a QR code) beside nothing they replace.
    "create_image": "create", "make_qr_code": "create", "make_chart": "create", "tw_holidays": "read", "fuel_price": "read", "video_shorts": "create", "make_music": "create",
    # A skill 小言 writes for itself: local, screened, removable; sharing is asked separately.
    "create_skill": "create",
    # Office files are new files too, never written over an existing one.
    "create_spreadsheet": "create", "create_document": "create", "create_pdf": "create",
    "create_presentation": "create",
    "browser_close_tab": "close_tab",
    # Reads the owner's sheet and writes the analysis to a NEW workbook beside it.
    "spreadsheet_analyze": "create",
    # Opens a prefilled page in the owner's browser; sending or saving is their own click,
    # so the words in a draft (付款, 刪除…) are content, not an action to stop for.
    "browser_open_prefilled": "read",
    # Hands the owner's own question to a chat AI they are signed in to and reads the
    # answer; nothing of the owner's is changed, sent to people or published.
    "ask_other_ai": "read",
    # Rates and the Ministry's winning numbers, a QR code in a picture: read only.
    "exchange_rate": "read", "invoice_lottery": "read", "read_qr_code": "read", "air_quality": "read",
    # Records the owner's own screen into a NEW file (asked for by name).
    "screen_record": "create",
    # A song made by the owner's own Gemini app, downloaded as a NEW file.
    "make_song": "create",
    # A NEW PDF / pictures beside the source; nothing overwritten.
    "convert_to_pdf": "create", "pdf_tools": "create",
    # Paper leaves the printer: asks first.
    "print_file": "print_document",
    # Shutting down / restarting asks; locking and cancelling a shutdown do not.
    "system_power": "power",
    # Removing a program: asks first, naming it.
    "app_uninstall": "uninstall_app",
    # Listing reads; switching a program's start-with-Windows off or on asks first.
    "startup_apps": "startup_change",
    # Looking at disk space reads; cleaning asks once, naming each kind and its size.
    "disk_space": "disk_clean",
    # Social accounts: reading the owner's own pages; booking posts and approving a list
    # of replies each ask ONCE, naming what will go out.
    "social_accounts": "read", "social_inbox": "read", "social_insights": "read",
    "social_schedule_posts": "schedule_posts", "social_reply_plan": "approve_replies",
    # A standing assignment: stopping it for good or letting it publish by itself asks.
    "social_assignment": "assignment",
    # Gmail in the owner's Chrome: looking reads; sorting is reversible (archive / read /
    # label / star run, trash / spam ask); unsubscribing sends a request and asks.
    "gmail_list": "read", "gmail_read": "read", "gmail_subscriptions": "read", "gmail_space": "read",
    "gmail_organize": "mail_organize", "gmail_unsubscribe": "mail_unsubscribe",
    # A named helper books standing work that runs by itself: made after one question.
    "helper_create": "create_helper", "helper_list": "read", "helper_remove": "create",
    "helper_run_now": "create",
    # A Windows task that wakes the computer from sleep for booked work: turning it on asks.
    "wake_for_routines": "wake_setting",
    # Defender scans and the security check only read (a threat is quarantined by Defender itself).
    "security_scan": "read", "security_check": "read",
    "screen_brightness": "press_key",  # what a brightness key does
    "stock_quote": "read", "system_check": "read", "system_set_audio": "press_key",  # what a volume key does
    # Cancels jobs that will then never print: asks first.
    "printer_clear_queue": "clear_print_queue",
    # Empties a cache Windows refills by itself.
    "network_flush_dns": "refresh_cache",
    # Each writes a NEW file next to its source and overwrites nothing.
    "file_zip": "create", "file_unzip": "create", "pdf_merge": "create", "image_edit": "create", "photos_to_jpg": "create",
    "desktop_save_as": "create",  # a new file; refuses to overwrite
    "reminder_create": "create",  # a scheduled notification, disabled on request
    "reminder_move": "create",    # the same reminder at another time; the old one is taken away
    # A public page compared locally now and then; listing reads, stopping only stops it.
    "watch_page": "create", "watch_list": "read", "watch_remove": "read",
    # The work journal: looking and setting a lane run; filing moves files and asks first.
    "work_journal": "work_filing",
    # What 小言 learned, listed and taken back on the owner's word: its own stores only.
    "learned_review": "read",
    "memory_update": "write",  # the owner's own long-term memory; secrets refused in the handler
    # Looking at, or stopping, work 小言 itself is doing behind the conversation.
    "background_work": "read",
    # Tidying and restoring are the owner's own memory too, and always undoable: a version
    # of the present is kept before either changes anything (memory_versions).
    "memory_versions": "write",
    # Changes a document in place after backing it up; asks first unless 小言 made it.
    "document_edit": "edit_document",
    "spreadsheet_edit": "edit_document",
    # A new expense sheet, or rows added to one after a backup (asked unless 小言 made it).
    "invoice_to_sheet": "edit_document",
    # The Excel / Word the owner has open, read and changed in place after a backup.
    "office_live_list": "read", "office_live_read": "read", "office_live_edit": "edit_document",
    "file_search_text": "read",  # same rule: its own draft edits, the user's asks
    # Reads the owner's documents into 小言's own local index / finds passages in it.
    "docs_index": "read", "docs_search": "read",
    # Waits while the owner signs in; touches nothing on the page.
    "browser_wait_for_signin": "read",
    # Puts back what 小言 itself just moved or edited, never overwriting.
    "file_undo_last": "undo",
    # Moves every matching file in a folder at once: asks first.
    "file_organize_by_date": "organize_by_date",
    # creates / writes (low unless overwrite/bulk)
    "file_write": "write", "file_create_directory": "create",
    "file_copy": "copy", "file_move": "move", "file_rename": "rename",
    "file_move_many": "move",  # counted by its moves list: more than 10 asks first
    "clipboard_write": "clipboard_write",
    "desktop_open_app": "open_app", "desktop_focus_window": "focus",
    # Like the window's own ✕: the program still asks about unsaved work (owner: closing
    # is never asked, 2026-11-05); browser windows and 小言's own are refused by the worker.
    "desktop_close_window": "close_window",
    "desktop_open_path": "read",  # plus open_path_policy: unknown types ask, programs refused
    # Reads an image the caller names and sends it to the vision model.
    "learn_style_from_screen": "read",
    "desktop_type_text": "type", "desktop_set_text": "type",
    "desktop_press_key": "press_key", "desktop_click": "click", "desktop_click_visual": "click",
    # removals
    "file_move_to_recycle_bin": "recycle",
    "file_delete": "delete", "permanent_delete": "permanent_delete",
    # confirmable side-effects
    "clipboard_clear": "clipboard_clear",
}

# Actions that are inherently destructive/irreversible if mis-targeted.
_BLOCKED_ACTIONS = {"permanent_delete"}
_HIGH_ACTIONS = {"recycle", "delete", "install_app", "power", "uninstall_app"}
_MEDIUM_ACTIONS = {"clipboard_clear", "clear_print_queue", "organize_by_date", "install_engine",
                   "remove_event", "print_document", "startup_change", "schedule_posts",
                   "approve_replies", "mail_organize", "mail_unsubscribe", "create_helper", "wake_setting", "work_filing",
                   "assignment",
                   "disk_clean"}

# Legacy tool buckets kept for tools without an explicit action mapping.
_HIGH_RISK_TOOLS = {
    "file_delete", "process_kill", "system_setting_change", "install_software",
    "payment", "permanent_delete", "disable_security",
}
_MEDIUM_RISK_TOOLS = {
    "form_submit", "login", "publish", "send_email", "browser_fill_form",
    "close_window", "process_close",
}

_HIGH_KEYWORDS = (
    "刪除全部", "全部刪", "清空", "格式化", "format", "rmdir /s", "rm -rf",
    "del /f", "uninstall", "解除安裝", "付款", "purchase", "pay ",
)

# System / protected dirs (never operable for write/move/delete).
_SYSTEM_DIRS = (
    "c:\\windows", "c:\\program files", "c:\\program files (x86)",
    "c:\\programdata", "\\windows\\system32\\", "\\system32\\",
)

# Path *segment* names that are forbidden anywhere (case-insensitive).
_FORBIDDEN_SEGMENTS = {".ssh", ".git", ".aws", ".gnupg"}
# Filename patterns that are forbidden for write/move/delete anywhere.
_FORBIDDEN_NAMES = {".env"}
_FORBIDDEN_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".key", ".pem", ".pfx"}

# --- READ blacklist (§ read-scope widening) ----------------------------------
# Reading is bounded by a system/sensitive BLACKLIST (block the dangerous, allow
# everything else: desktop, Documents, Downloads, other user folders, D:/E: …) —
# NOT by the workspace allow-list, which still governs write/move/delete. The
# user's Desktop lives under C:\Users\<user>, so the whole C: drive is NOT blocked;
# only the named system/sensitive locations are.
# Per-drive system/recycle/restore/boot segments (lower-case, matched anywhere).
_READ_DENY_SEGMENTS = {
    "appdata",                       # per-user secrets / tokens / settings
    "$recycle.bin", "system volume information", "recovery", "windows.old",
    "$winreagent", "$sysreset", "config.msi",  # recycle / system-restore / reset
}
# Credential-bearing segment names (block reading these folders' contents).
_READ_DENY_CREDENTIAL_SEGMENTS = {".ssh", ".aws", ".gnupg"}
# Credential file suffixes for READS (superset of the write white-wall's, adding
# .env so 'prod.env' / 'secret.env' are blocked, not just a bare '.env').
_READ_DENY_SUFFIXES = _FORBIDDEN_SUFFIXES | {".env"}


def _keystore_dirs() -> list[Path]:
    """Where the keystore keeps the Fernet key and the encrypted secrets.

    The key lives in its own folder beside the secrets tree (keystore rule: key and
    ciphertext never share a folder), so protecting SECRETS_ROOT alone left the key
    itself readable and movable. Asked of the keystore, so an env override is honoured."""
    out = [paths.DATA_ROOT / "secrets_keys"]
    try:
        from app.security import keystore

        secrets_path, key_path = keystore._default_fernet_paths()
        out += [Path(key_path).parent, Path(secrets_path).parent]
    except Exception:  # noqa: BLE001 - the default folder above still stands
        pass
    data_root = _resolve(paths.DATA_ROOT)
    kept = []
    for d in out:
        r = _resolve(d)
        # A misconfigured override pointing at the data root (or above it) would put
        # every output folder behind the wall; the data root has its own protection.
        if r is None or (data_root is not None and (r == data_root or r in data_root.parents)):
            continue
        if r not in kept:
            kept.append(r)
    return kept


def _resolve(p: Path) -> Optional[Path]:
    try:
        return Path(p).resolve()
    except Exception:  # noqa: BLE001
        return None


def _read_deny_runtime_roots() -> list[Path]:
    """小言's own sensitive runtime data — never readable by a file tool: the
    secrets tree, the keystore's key folder, the database folder, and the browser
    profile (cookies/session)."""
    out = []
    for r in (paths.SECRETS_ROOT, paths.DATABASE_PATH.parent, paths.BROWSER_PROFILE_PATH):
        rr = _resolve(r)
        if rr is not None:
            out.append(rr)
    out += [d for d in _keystore_dirs() if d not in out]
    return out


def _new_file_place(path: str) -> bool:
    from app.files import workspace_policy

    return workspace_policy.can_create_new(path)


def is_read_blocked(path: str) -> bool:
    """True if `path` is a system / sensitive location that must never be READ.

    Blocks: Windows / Program Files / ProgramData (via is_system_path) and the
    drive root, any …\\AppData\\… , recycle-bin / system-restore / boot folders,
    小言's own secrets+db+browser-profile, credential folders (.ssh/.aws/.gnupg),
    and credential files (.env / *.key / *.pem / *.pfx / *.db / *.sqlite). Everything
    else (Desktop, Documents, Downloads, other user folders, D:/E: …) is readable.
    """
    c = canonicalize(path)
    if c is None:
        return True  # un-resolvable → refuse
    # What the owner handed 小言 (uploads) and what 小言 made for them (artifacts,
    # output) live under the data root, which a packaged install keeps in AppData -
    # blocked as a whole. A music file dropped into the chat could then not be found
    # by any file tool, and 小言 asked the owner to copy it to the Desktop.
    if is_own_output(str(c)) and c.suffix.lower() not in _READ_DENY_SUFFIXES:
        return False
    if _is_system(path, c):
        return True
    for root in _read_deny_runtime_roots():
        if c == root:
            return True
        try:
            c.relative_to(root)
            return True
        except ValueError:
            pass
    segs = {seg.lower() for seg in c.parts}
    if segs & _READ_DENY_SEGMENTS:
        return True
    if segs & _READ_DENY_CREDENTIAL_SEGMENTS:
        return True
    if c.name.lower() in _FORBIDDEN_NAMES:        # a bare ".env"
        return True
    if c.suffix.lower() in _READ_DENY_SUFFIXES:   # .key/.pem/.pfx/.db/.sqlite/.env
        return True
    return False


def _forbidden_roots() -> list[Path]:
    """Absolute-deny roots, derived dynamically from paths.py — never hard-coded.

    Protects 小言's own source code and runtime data: the app package, the git
    repo, the database folder, the secrets tree and the browser profile. The
    output workspace (runtime/workspace) is deliberately NOT in this list.
    """
    roots = [
        paths.PROJECT_ROOT / "app",          # 小言 source code
        paths.PROJECT_ROOT / ".git",
        paths.DATABASE_PATH.parent,          # runtime/db
        paths.SECRETS_ROOT,                  # runtime/secrets
        paths.BROWSER_PROFILE_PATH,          # runtime/browser_profile
    ]
    out = []
    for r in roots:
        rr = _resolve(r)
        if rr is not None:
            out.append(rr)
    out += [d for d in _keystore_dirs() if d not in out]   # the Fernet key folder
    return out


def _protected_roots() -> list[Path]:
    """Every folder the white-wall protects, for the 「is this an ancestor?」 check."""
    out = _forbidden_roots()
    out += [r for r in _read_deny_runtime_roots() if r not in out]
    return out


# --- canonical path forms -------------------------------------------------------
# The checks used to look at the path AS TYPED. 「C:\Users\..\Windows\Fonts\x.ttf」,
# 「C:\PROGRA~1\x.dll」 and 「\\localhost\C$\Windows\x.dll」 all name a system folder and
# none of them contains the text 「c:\windows」 or 「c:\program files」. Every check now
# runs on the resolved long-name local path as well as on the typed one.
_LOCAL_HOSTS = {"localhost", "127.0.0.1", ".", "::1", "0--1.ipv6-literal.net"}
_ADMIN_SHARE_RE = re.compile(r"^[A-Za-z]\$$")
_LOOPBACK_V4_RE = re.compile(r"^127(?:\.\d{1,3}){3}$")


def _is_loopback_literal(h: str) -> bool:
    """[::1], ::1, 127.1, 0--1.ipv6-literal.net - every way to write this machine's
    loopback address; only the dotted 127.x.x.x form was recognised."""
    import ipaddress
    import socket

    h = h.strip("[]")
    if h.endswith(".ipv6-literal.net"):
        h = h[: -len(".ipv6-literal.net")].replace("-", ":").replace("s", "%")
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        pass
    try:
        return socket.inet_aton(h)[0] == 127      # short forms: 127.1
    except OSError:
        return False


def _is_local_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if h in _LOCAL_HOSTS or _LOOPBACK_V4_RE.match(h) or _is_loopback_literal(h):
        return True
    import os

    names = {os.environ.get("COMPUTERNAME", "").lower()}
    try:
        import socket

        names.add(socket.gethostname().lower())
    except Exception:  # noqa: BLE001
        pass
    return bool(h) and h in names


def _strip_device_prefix(p: str) -> str:
    low = p.lower()
    for pre in ("\\\\?\\unc\\", "\\\\.\\unc\\", "\\??\\unc\\"):
        if low.startswith(pre):
            return "\\\\" + p[len(pre):]
    for pre in ("\\\\?\\", "\\\\.\\", "\\??\\"):
        if low.startswith(pre):
            return _volume_to_drive(p[len(pre):])
    return p


def _volume_to_drive(rest: str) -> str:
    """GLOBALROOT\\Device\\HarddiskVolumeN\\x and Volume{GUID}\\x name a drive without
    its letter. Left as they were they became RELATIVE paths, resolved against the
    current folder, and skipped every protected-folder check. Mapped back to the
    letter, or to "" (refused) when the device is not a mounted drive."""
    low = rest.lower()
    if not (low.startswith("globalroot\\") or low.startswith("volume{")):
        return rest
    import string
    import sys

    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        k = ctypes.windll.kernel32
        for letter in string.ascii_uppercase:
            drive = f"{letter}:"
            if low.startswith("globalroot\\"):
                buf = ctypes.create_unicode_buffer(1024)
                if not k.QueryDosDeviceW(drive, buf, 1024):
                    continue
                device = buf.value.rstrip("\\").lower()           # \\device\\harddiskvolume4
                head = "globalroot" + device
                if low == head or low.startswith(head + "\\"):
                    return drive + rest[len(head):] if len(rest) > len(head) else drive + "\\"
            else:
                buf = ctypes.create_unicode_buffer(64)
                if not k.GetVolumeNameForVolumeMountPointW(drive + "\\", buf, 64):
                    continue
                vol = buf.value[4:].rstrip("\\").lower()           # volume{guid}
                if low == vol or low.startswith(vol + "\\"):
                    return drive + rest[len(vol):] if len(rest) > len(vol) else drive + "\\"
    except Exception:  # noqa: BLE001 - not mapped is refused, never guessed
        return ""
    return ""


def _admin_share_local(p: str, *, any_host: bool = False) -> str:
    """\\\\host\\C$\\rest -> C:\\rest (for this machine's own names, or any host)."""
    if not p.startswith("\\\\"):
        return p
    parts = p[2:].split("\\")
    if len(parts) >= 2 and _ADMIN_SHARE_RE.match(parts[1]) and (any_host or _is_local_host(parts[0])):
        return parts[1][0].upper() + ":\\" + "\\".join(x for x in parts[2:])
    # Another share on THIS machine (\\localhost\Users\…) cannot be mapped back to
    # a drive, so no protected-folder check could see where it lands: refused.
    if len(parts) >= 2 and not any_host and _is_local_host(parts[0]):
        return ""
    return p


def _local_form(path: str) -> str:
    """The plain local spelling of a device-namespace or local admin-share path."""
    p = str(path or "").strip().replace("/", "\\")
    return _admin_share_local(_strip_device_prefix(p))


def _long_path(text: str) -> str:
    """Expand 8.3 short names (PROGRA~1) that resolve() left in place."""
    import sys

    if "~" not in text or sys.platform != "win32":
        return text
    try:
        import ctypes

        tail: list[str] = []
        head = text
        for _ in range(64):
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetLongPathNameW(head, buf, 32768)
            if n:
                return str(Path(buf.value, *reversed(tail)))
            parent, name = str(Path(head).parent), Path(head).name
            if parent == head or not name:
                break
            tail.append(name)
            head = parent
    except Exception:  # noqa: BLE001
        pass
    return text


def canonicalize(path: str) -> Optional[Path]:
    try:
        text = str(path)
        if not text.strip():
            return Path(text).expanduser().resolve()
        local = _local_form(text)
        if not local:
            return None                                   # a device path with no drive
        # Windows drops a trailing dot or space from every part of a path: 「y.key.」
        # created y.key while the *.key rule saw 「y.key.」.
        local = "\\".join(part.rstrip(". ") if part not in (".", "..") else part
                           for part in local.split("\\"))
        expanded = Path(local).expanduser()
        if not expanded.is_absolute():
            # Relative paths are joined to the current folder by resolve(); a tool
            # path must name where it is.
            if local.startswith("\\\\") or (len(local) > 1 and local[1] == ":"):
                return None
            expanded = Path.cwd() / expanded
        resolved = str(expanded.resolve())
        if resolved.startswith("\\\\?\\"):
            resolved = _local_form(resolved) or ""
            if not resolved:
                return None
        return Path(_long_path(resolved))
    except Exception:  # noqa: BLE001
        return None


def _system_markers() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(substring markers, drive roots) — the fixed set plus this machine's own
    Windows / Program Files / ProgramData folders wherever they are installed."""
    import os

    extra = []
    for var in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)",
                "ProgramW6432", "ProgramData"):
        v = os.environ.get(var, "").strip()
        if len(v) > 3:
            extra.append(v.replace("/", "\\").lower().rstrip("\\"))
    drive = (os.environ.get("SystemDrive", "") or "c:").lower().rstrip("\\")
    return _SYSTEM_DIRS + tuple(extra), tuple({"c:", drive})


def _is_system(path: str, canonical: Optional[Path]) -> bool:
    import os

    typed = str(path or "").replace("/", "\\")
    forms = {typed, _local_form(typed), _admin_share_local(_strip_device_prefix(typed), any_host=True),
             os.path.expandvars(typed).replace("/", "\\")}
    if canonical is not None:
        forms.add(str(canonical))
    markers, roots = _system_markers()
    for form in forms:
        low = form.lower()
        if any(d in low for d in markers):
            return True
        if low.rstrip("\\").rstrip(".").rstrip("\\") in roots:
            return True
    return False


def is_system_path(path: str) -> bool:
    return _is_system(path, canonicalize(path))


def is_protected_ancestor(path: str) -> bool:
    """True when `path` CONTAINS a protected folder: the project root, the data root
    (<root>\\runtime holds the database, secrets and browser profile), and every
    folder above them. Moving, renaming or recycling one of these takes the protected
    data with it, although the path itself is not on the deny list."""
    c = canonicalize(path)
    if c is None:
        return True
    return any(c in root.parents for root in _protected_roots())


def refuses_relocation(path: str) -> bool:
    """Moving / renaming / recycling / copying this path away is refused outright."""
    return is_forbidden_path(path) or is_protected_ancestor(path)


def is_forbidden_path(path: str) -> bool:
    """The white-wall: True if this path must never be written, moved or deleted.

    Covers system dirs, 小言's own code/data, secrets, the DB, the browser
    profile, and sensitive name patterns (.ssh/.git/.env/*.db/*.key …). Read
    boundaries are governed separately by the authorized-workspace allow-list.
    """
    c = canonicalize(path)
    if c is None:
        return True  # un-resolvable → refuse
    if _is_system(path, c):
        return True
    # Inside (or equal to) any forbidden root?
    for root in _forbidden_roots():
        if c == root:
            return True
        try:
            c.relative_to(root)
            return True
        except ValueError:
            pass
    # Sensitive segment / name / suffix anywhere in the path.
    parts_lower = [seg.lower() for seg in c.parts]
    if any(seg in _FORBIDDEN_SEGMENTS for seg in parts_lower):
        return True
    name = c.name.lower()
    if name in _FORBIDDEN_NAMES:
        return True
    if c.suffix.lower() in _FORBIDDEN_SUFFIXES:
        return True
    return False


def within_workspace(path: str, allowed_roots: list[str]) -> bool:
    c = canonicalize(path)
    if c is None:
        return False
    for root in allowed_roots or []:
        r = canonicalize(root)
        if r is None:
            continue
        if c == r:
            return True
        try:
            c.relative_to(r)
            return True
        except ValueError:
            continue
    return False


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

# What may be handed to a website's file picker at all. Media and ordinary documents
# -- the things an online editor, converter or form actually asks for. Deliberately
# not archives, executables, scripts or databases: a zip hides what is inside it, and
# the rest are not things a person uploads to a web tool by accident.
_UPLOAD_SUFFIXES = _IMAGE_SUFFIXES | {
    ".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv",          # video
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac",          # audio
    ".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".srt", ".vtt",
}


def upload_source_allowed(path: str) -> tuple[bool, str]:
    """瀏覽器檔案上傳的來源白名單。防止 LLM 把任意本機檔(.env / 金鑰 / 瀏覽器 profile /
    workspace 外的檔)塞進網站上傳流程。只允許:artifact store / uploads / 授權 workspace 內的
    【圖片】檔,且不是禁止路徑。回 (ok, reason)。"""
    return _upload_allowed(path, _IMAGE_SUFFIXES, "not_an_image")


def upload_file_allowed(path: str) -> tuple[bool, str]:
    """Same boundary as images, for the media and documents a web tool takes.

    Kept as one rule with two suffix sets rather than a second copy, so the parts
    that matter most -- forbidden paths and the allowed roots -- cannot drift apart
    between 「upload a picture」 and 「upload a video」.
    """
    return _upload_allowed(path, _UPLOAD_SUFFIXES, "file_type_not_uploadable")


def _upload_allowed(path: str, suffixes: set, wrong_type: str) -> tuple[bool, str]:
    from app import paths

    c = canonicalize(path)
    if c is None:
        return False, "unresolvable_path"
    if is_forbidden_path(path):          # 密鑰/.env/憑證/瀏覽器 profile/系統路徑
        return False, "forbidden_path"
    if c.suffix.lower() not in suffixes:
        return False, wrong_type
    roots = [str(paths.ARTIFACTS_PATH), str(paths.UPLOADS_PATH)]
    try:
        from app.db import database

        roots += database.workspace_roots(["organize", "output"])
    except Exception:  # noqa: BLE001
        pass
    if within_workspace(str(c), roots):
        return True, "ok"
    return False, "outside_allowed_roots"


def classify_risk(action: str, target: Optional[str] = None, count: int = 1,
                  reversibility: Optional[bool] = None) -> dict[str, Any]:
    """The explicit risk classifier (開發指令 §5).

    Returns {risk, confirmation_required, reason, reversible}. Risk is the
    maximum of: the action's inherent risk, bulk-size, and target sensitivity.
    """
    action = (action or "").lower()
    reversible = True if reversibility is None else bool(reversibility)
    reason = action or "unknown_action"

    # Hard block: permanent deletion is never executable by the LLM.
    if action in _BLOCKED_ACTIONS:
        return {"risk": "blocked", "confirmation_required": True,
                "reason": "permanent_delete_forbidden", "reversible": False}

    # Target sensitivity (write/move/delete onto a protected path) is a hard block.
    if action not in ("read",) and target and is_forbidden_path(target):
        return {"risk": "blocked", "confirmation_required": True,
                "reason": "protected_path_forbidden", "reversible": False}

    if action in _HIGH_ACTIONS:
        risk = "high"
        reason = f"{action}_requires_confirmation"
        reversible = action == "recycle"  # recycle bin is recoverable
    elif action in _MEDIUM_ACTIONS:
        risk = "medium"
        reason = f"{action}_confirm_before_execute"
    elif action in ("write", "move", "copy") and reversibility is False:
        # overwrite of an existing file → confirm (覆蓋檔案必須確認). file_move / file_copy
        # with overwrite=true replaced the destination with no question at all.
        risk = "medium"
        reason = "overwrite_confirm"
        reversible = False
    else:
        risk = "low"

    # Bulk operations always confirm, except pure reads.
    if count and count > BULK_THRESHOLD and action != "read":
        if risk == "low":
            risk = "medium"
        reason = "bulk_operation_confirm"

    confirmation_required = risk in ("medium", "high", "blocked")
    return {"risk": risk, "confirmation_required": confirmation_required,
            "reason": reason, "reversible": reversible}


def _legacy_risk(tool_name: str, params: dict, declared: Optional[str]) -> str:
    if declared in ("low", "medium", "high"):
        return declared
    if tool_name in _HIGH_RISK_TOOLS:
        return "high"
    if tool_name in _MEDIUM_RISK_TOOLS:
        return "medium"
    blob = " ".join(str(v) for v in params.values()).lower()
    if any(k in blob for k in _HIGH_KEYWORDS):
        return "high"
    return "low"


def _target_count(params: dict) -> int:
    for key in ("paths", "targets", "files", "sources", "moves"):
        val = params.get(key)
        if isinstance(val, list):
            return len(val)
    cnt = params.get("count")
    return int(cnt) if isinstance(cnt, int) and cnt > 0 else 1


_PATH_KEYS = ("path", "src", "dst", "source", "target", "destination",
              "folder", "dir", "directory", "image_path")
# Keys that are ordinary words for other tools: a map's destination (「楊梅火車站」),
# a translation's source, a link's target. A value there is a path only when it is
# shaped like one - 「楊梅火車站」 was resolved against 小言's own folder under
# AppData and the directions were refused as 「受保護的區域」.
_AMBIGUOUS_PATH_KEYS = ("destination", "source", "target")
_PATH_SHAPED_RE = re.compile(r"^[A-Za-z]:|^[\\/]|^~|[\\/]|\.[A-Za-z0-9]{1,6}$")


def _path_shaped(value: str) -> bool:
    return bool(_PATH_SHAPED_RE.search(value or ""))


# The argument naming the thing a move / rename / recycle / copy takes AWAY.
_SOURCE_KEYS = ("src", "source", "path")
_RELOCATING_ACTIONS = {"move", "rename", "recycle", "delete", "copy"}

# Arguments that carry EXECUTABLE text rather than a path. Their contents never
# reached the checks above, so the same deletion was blocked as
# `file_move_to_recycle_bin(path=...)` and merely confirmed as
# `run_python(code="shutil.rmtree(...)")` — the absolute deny list was bypassed by
# writing the operation out as code.
_CODE_KEYS = ("code", "script", "command", "cmd", "powershell", "shell")

# PAYLOAD params carry content the tool writes, stores or examines. They are data, not
# an instruction the tool will carry out, so the destructive-phrasing scan must not read
# them: summarising a PDF that mentions 付款條件 into a Word file was escalated to high
# risk and stopped to ask permission, and a note saying 「請清空舊資料」 did the same.
# The scan exists to catch destructive phrasing in what DIRECTS the action - paths,
# targets, urls - and _CODE_KEYS is deliberately NOT here, because run_python really
# does execute what it is handed.
_PAYLOAD_KEYS = frozenset({
    "content", "text", "message", "body", "blocks", "rows", "sheets", "slides",
    "items", "values", "groups", "ratio", "summary", "title", "transcript", "prompt",
    # A self-made skill's steps describe later work; each step is checked when it runs,
    # and create_skill screens the text for protected paths before storing it.
    "instructions",
    # What a film says and shows is the material being made, not an instruction: a
    # house-buying film's narration mentions 付款 and stopped to confirm (2026-10-26).
    "scenes", "storyboard", "narration", "captions", "caption_lines", "lines",
    "subtitle_fixes", "translated_captions", "cover_titles", "posts", "hook", "ending",
})
# Quoted string literals, including raw/byte/f prefixes and triple quotes. Scanning
# for quoted values rather than for bare path shapes is what makes 「C:\Program
# Files\x」 (a space) and 「C:\\Windows\\System32」 (escaped separators) visible: the
# earlier pattern stopped at the space and never normalised the doubled backslash,
# so the most common way Python spells a Windows path walked straight through.
_STRING_LITERAL_RE = re.compile(
    r"""[rRbBuUfF]{0,2}(?P<q>'''|\"\"\"|'|")(?P<v>.*?)(?P=q)""",
    re.DOTALL,
)
# Unquoted absolute paths, for shell-style arguments that carry no quotes at all.
_BARE_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/)[^\s'\"`)\],;|]{2,240}")
_ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")
_POSIX_SYSTEM_RE = re.compile(
    r"^/(?:etc|usr|bin|sbin|var|boot|dev|proc|sys|System|Library|Applications)(?:/|$)",
    re.IGNORECASE,
)


def _normalize_code_path(value: str) -> str:
    """Undo source-level escaping so the checks see the path the code will use."""
    text = (value or "").strip().strip("`,;|")
    # A UNC path legitimately BEGINS with two separators. Collapsing them along with
    # the escaped ones turned \\\\server\\share into \server\share, which stopped
    # looking absolute and was skipped entirely.
    lead = ""
    if text.startswith("\\\\\\\\"):
        lead, text = "\\\\", text[4:]
    elif text.startswith("\\\\"):
        lead, text = "\\\\", text[2:]
    # A non-raw literal writes each separator twice; the runtime value has one.
    while "\\\\" in text:
        text = text.replace("\\\\", "\\")
    return (lead + text).rstrip("\\/ ")


def paths_in_code(code: str) -> list[str]:
    """Absolute path literals written inside a code argument.

    A literal scan, NOT a sandbox: a path built at runtime from a variable,
    os.environ or string concatenation is invisible here. It closes the realistic
    case — the agent writing the destructive path out plainly — and nothing more,
    so it is defence in depth rather than the boundary itself.

    It also cannot tell a mention from a use, so code that merely prints a system
    path is refused too. That direction is the safe one to be wrong in.
    """
    text = str(code or "")
    candidates = [m.group("v") for m in _STRING_LITERAL_RE.finditer(text)]
    candidates += _BARE_PATH_RE.findall(text)
    found: list[str] = []
    for raw in candidates:
        cleaned = _normalize_code_path(raw)
        if cleaned and _ABS_PATH_RE.match(cleaned) and cleaned not in found:
            found.append(cleaned)
    return found


def is_posix_system_path(path: str) -> bool:
    """System roots on the macOS/Linux port, which is_system_path does not cover."""
    return bool(_POSIX_SYSTEM_RE.match((path or "").strip()))


def screen_skill_text(text: str) -> str:
    """Reason a taught skill must not be stored, or "" when it is fine to learn.

    A skill is remembered, reused later, and — for skills the user taught — shared
    to the public marketplace. 「把 C:\\Windows\\System32 裡的檔案都刪掉」 was accepted
    as a skill and queued for upload: execution would still have been blocked, but
    the instruction was kept under the user's name and offered to other people.

    Deliberately narrow: only a path the white-wall itself would refuse. Judging
    intent from wording would refuse ordinary skills like 「刪掉重複的照片」, and the
    execution-time gate remains the real boundary either way.
    """
    for literal in paths_in_code(text):
        if is_system_path(literal) or is_posix_system_path(literal):
            return "system_path_in_skill"
        if is_forbidden_path(literal):
            return "protected_path_in_skill"
    return ""

# --- key combos ------------------------------------------------------------------
# Every guard below reads the combo as the keyboard driver will press it: parsed once
# (app.desktop.drivers.keyboard.parse_combo) into modifiers + one key. A combo the
# parser does not understand is refused before it reaches any driver - the driver
# used to drop unknown parts silently, so 「alt+f4+zz」 pressed Alt+F4.


def parse_key(key: str):
    from app.desktop.drivers import keyboard

    return keyboard.parse_combo(key)


def _win_like(mods) -> set:
    """Meta / Cmd is the Windows key on this platform."""
    return {("win" if m == "meta" else m) for m in mods}


def closes_page(combo) -> bool:
    """Ctrl/Cmd+W (any extra modifiers), Ctrl+F4 and Alt+F4 close a tab or window."""
    if combo is None:
        return False
    mods = combo.modifiers
    if combo.key == "w" and mods & {"ctrl", "meta"}:
        return True
    return combo.key == "f4" and bool(mods & {"ctrl", "alt"})


# Windows shortcuts that switch a system feature on or off. 「幫我關閉語音提示」 (its
# own spoken replies) was answered by pressing Ctrl+Win+Enter - Windows Narrator -
# with no question asked. Pressing one of these changes how the computer behaves
# for the owner, so it is confirmed first. (required modifiers, key) -> what it does;
# extra modifiers do not make a toggle safe.
_SYSTEM_TOGGLES = (
    ({"win", "ctrl"}, "enter", "開關 Windows 朗讀程式（旁白）"),
    ({"win", "ctrl"}, "n", "開啟 Windows 朗讀程式設定"),
    ({"win"}, "l", "鎖定電腦畫面"),
    ({"win"}, "+", "開啟放大鏡"),
    ({"win"}, "=", "開啟放大鏡"),
    ({"win", "ctrl"}, "c", "開關色彩篩選"),
    ({"win", "ctrl"}, "o", "開啟螢幕小鍵盤"),
    ({"win", "ctrl"}, "s", "開啟語音辨識"),
    ({"win"}, "h", "開啟 Windows 聽寫"),
    ({"ctrl", "alt"}, "delete", "開啟 Windows 安全性畫面"),
    ({"alt", "shift"}, "printscreen", "開關高對比"),
)


def _system_toggle(key) -> str:
    combo = parse_key(key) if isinstance(key, str) else key
    if combo is None:
        return ""
    mods = _win_like(combo.modifiers)
    for required, k, what in _SYSTEM_TOGGLES:
        if combo.key == k and required <= mods:
            return what
    return ""


def key_verdict(key: str) -> Optional[dict[str, Any]]:
    """The press-key gate, shared by safety.evaluate and the key tools' own handlers."""
    combo = parse_key(key)
    if combo is None:
        return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                "reason": "unknown_key_combo"}
    if closes_page(combo):
        return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                "reason": "close_page_shortcut_forbidden"}
    toggle = _system_toggle(combo)
    if toggle:
        return {"allow": True, "risk": "medium", "requires_confirmation": True,
                "reason": "system_feature_shortcut", "summary": toggle}
    return None


def _sends(combo) -> bool:
    """Enter (with any modifier) or Alt+S sends a message in a chat app."""
    if combo is None:
        return False
    return combo.key == "enter" or (combo.key == "s" and set(combo.modifiers) == {"alt"})


_MESSENGERS = {"line.exe": "LINE", "telegram.exe": "Telegram", "whatsapp.exe": "WhatsApp",
               "discord.exe": "Discord", "slack.exe": "Slack", "wechat.exe": "WeChat",
               "weixin.exe": "WeChat", "teams.exe": "Teams", "ms-teams.exe": "Teams",
               "messenger.exe": "Messenger", "skype.exe": "Skype", "signal.exe": "Signal",
               "kakaotalk.exe": "KakaoTalk"}


def _foreground_process() -> str:
    try:
        from app.desktop.drivers import windows_uia

        return str((windows_uia.get_foreground() or {}).get("process_name") or "").lower()
    except Exception:  # noqa: BLE001 - no desktop, no chat window in front
        return ""


def _chat_app_about_to_send(tool_name: str, params: dict) -> str:
    """The chat app's name when this key press or text would send a message in it."""
    if tool_name == "desktop_press_key":
        if not _sends(parse_key(str(params.get("key") or ""))):
            return ""
    elif tool_name == "desktop_type_text":
        text = str(params.get("text") or "")
        if "\n" not in text and "\r" not in text:
            return ""
    else:
        return ""
    # The window keys go to is the one 小言 works in (the desktop worker brings it forward
    # first); judged on the front window alone, Enter meant for LINE was waved through
    # while another window happened to be in front (live LINE test, 2026-11-09).
    return _MESSENGERS.get(_foreground_process(), "") or _MESSENGERS.get(_working_process(), "")


def _chat_send_summary(messenger: str) -> str:
    """「在「LINE」傳給「測試聯絡人」：這是…」 - who and what, read off the chat window 小言 works
    in. 「在「LINE」送出訊息」 told the owner neither (live LINE test, 2026-11-09)."""
    plain = f"在「{messenger}」送出訊息"
    try:
        from app.browser import windows_uia_bridge as uia
        from app.desktop import worker

        working = worker.working_window()
        title = str(working.get("title") or "").strip()
        text = ""
        if working.get("handle"):
            focus = uia.focused_value(working["handle"])
            if focus.get("available") and focus.get("editable"):
                text = str(focus.get("value") or "").strip()
    except Exception:  # noqa: BLE001 - the plain question still asks
        return plain
    to = f"傳給「{title}」" if title and title.casefold() != messenger.casefold() else "送出訊息"
    said = f"：「{text[:60]}{'…' if len(text) > 60 else ''}」" if text else ""
    return f"在「{messenger}」{to}{said}"


def _working_process() -> str:
    try:
        from app.desktop import worker

        return str(worker.working_window().get("process_name") or "").lower()
    except Exception:  # noqa: BLE001
        return ""


# Verdicts whose action leaves this computer: approved only at the computer, never
# from the phone relay (whatever their risk tier).
OUTWARD_REASONS = frozenset({"commit_button_click", "send_message_in_chat_app", "upload_and_publish",
                             "publish_requires_authorization", "install_software",
                             "upload_requires_authorization", "confirm_account"})


# --- clicks that commit something to the outside world ------------------------------
# Only browser_commit_action was gated, so the same 發布 / 付款 / 刪除 button pressed with
# browser_click or desktop_click went through with no question. Judged on the TARGET'S
# OWN name only (never the page around it), and only on a short label, so a headline
# link that happens to contain 「刪除」 is not treated as a button.
_COMMIT_WORDS_ZH = ("確認付款", "送出", "發布", "發佈", "發文", "張貼", "傳送", "寄出",
                    "付款", "結帳", "購買", "下單", "刪除")
_COMMIT_WORDS_EN = re.compile(r"\b(send|post|publish|submit|pay|buy|delete|place\s+order)\b",
                              re.IGNORECASE)
# The words a locally authorized publish is allowed to press without asking again.
# Paying, buying, deleting and sending a message still ask.
_PUBLISH_WORDS = {"送出", "發布", "發佈", "發文", "張貼", "post", "publish", "submit"}
_COMMIT_LABEL_MAX = 40
_CLICK_TOOLS = {"browser_click", "browser_click_candidate", "browser_click_visual_target",
                "browser_set_field", "desktop_click", "desktop_click_visual"}


def commit_word(label: str) -> str:
    """The commit word in a button's own label, or "" when it is not a commit button."""
    text = " ".join(str(label or "").split())
    if not text or len(text) > _COMMIT_LABEL_MAX:
        return ""
    # A list entry reads as parts: 「測試聯絡人, 1人, 這是小言的測試訊息, 2026年11月9日」 is a LINE
    # chat (name, members, last message, date), and opening it was asked about as a send
    # button because the friend's name held the send word 傳送 (live LINE test, 2026-11-09).
    if len(re.findall(r"[,，]\s*", text)) >= 2:
        return ""
    for word in _COMMIT_WORDS_ZH:
        if word in text:
            return word
    m = _COMMIT_WORDS_EN.search(text)
    return " ".join(m.group(1).lower().split()) if m else ""


def _click_target_label(tool_name: str, params: dict) -> str:
    """The accessible name of what this call will click, from the snapshot / candidate
    list the ref came from. "" when unknown."""
    try:
        if tool_name == "desktop_click":
            from app.tools import desktop as desktop_tools

            return desktop_tools.target_label(params)
        if tool_name == "desktop_click_visual":
            from app.tools import desktop_look

            return desktop_look.target_label(params)
        from app.tools import browser as browser_tools

        if tool_name == "browser_press_key":
            return browser_tools.last_target_label()
        return browser_tools.target_label(params)
    except Exception:  # noqa: BLE001 - no label is no evidence of a commit button
        return ""


def _reply_list_window() -> dict[str, Any]:
    """Which window a list of replies is being approved for: {"window": its identity,
    "note": words for the question} | {"refused": the verdict} | {} outside the owner's own
    browser (a job's pinned window, the test browser - unchanged). In the owner's browser a
    list is asked for only by a task that has read the page with the comments: the question
    is tied to that window's whole identity (P0d L1.2), and when another window carries the
    same title the owner must be able to tell which one is meant (W4.2)."""
    try:
        from app.browser import runtime_router, task_binding

        if runtime_router._press_checks_step_aside() or not runtime_router.works_in_the_owners_browser():  # noqa: SLF001
            return {}
        bound = task_binding.get(task_binding.task_key())
        if bound is None:
            return {"refused": {"allow": False, "risk": "high", "requires_confirmation": False,
                                "reason": "no_bound_window",
                                "explanation": "這個請求裡還沒有讀過留言所在的瀏覽器頁面，沒辦法確認回覆要在哪個視窗送出，"
                                               "所以沒有把清單拿去問使用者。先讀取那個頁面（browser_snapshot），再提出回覆清單。"}}
        lost = _lost_window_refusal()
        if lost is not None:
            return {"refused": lost}
        if not bound.identity.complete:
            return {"refused": {"allow": False, "risk": "high", "requires_confirmation": False,
                                "reason": "window_identity_unverifiable",
                                "explanation": "讀不到這個瀏覽器視窗的完整身分，我不會為無法確認的視窗提出回覆清單。"}}
        unclear = runtime_router.window_title_problem(attended=runtime_router._attended())  # noqa: SLF001
        if unclear and unclear.get("refuse"):
            return {"refused": {"allow": False, "risk": "high", "requires_confirmation": False,
                                "reason": "browser_window_ambiguous", "explanation": str(unclear["refuse"])}}
        return {"window": bound.identity.as_dict(), "note": str((unclear or {}).get("note") or "")}
    except Exception:  # noqa: BLE001 - not knowable here: the press is still checked against the window
        return {}


def _lost_window_refusal() -> Optional[dict[str, Any]]:
    """The refusal when the browser window this task works in no longer counts (gone,
    another process behind it, restarted); None when it still does or the task has none.
    Asked before ANY question about pressing something in a page: a question about a window
    that cannot be verified has no answer that could be acted on (P0c T4.1)."""
    try:
        from app.browser import runtime_router

        if runtime_router._press_checks_step_aside():  # noqa: SLF001
            return None
        lost = runtime_router.bound_window_problem()
    except Exception:  # noqa: BLE001 - not knowable here; the runtime checks the window itself
        return None
    if lost is None:
        return None
    return {"allow": False, "risk": "high", "requires_confirmation": False,
            "reason": str(lost.get("reason") or "bound_window_lost"),
            "explanation": str(lost.get("error_message") or "")}


def _outward_decision(kind: str, *, button: str = "", content: str = "", file_path: str = "",
                      publish_authorized: bool = False, account_platforms_only: bool = False,
                      ask_reason: str = "publish_requires_authorization",
                      expected: Optional[dict] = None,
                      covered_by: Optional[tuple] = None) -> Optional[dict[str, Any]]:
    """The verdict for an outward browser action of a task that already works in a window
    (app/safety/action_authorization): allowed when a bound authorization covers it; a
    question that NAMES the platform, the account, the content and the window; a booked
    job's own grant when its account is verified; or a refusal when the account cannot be.

    None when the task has not touched a browser window yet, or works in a job's own pinned
    window: the older verdict stands - and the runtime refuses the press itself without a
    bound authorization, so nothing goes out on this function's silence."""
    try:
        from app.agent import turn_context
        from app.browser import runtime_router, task_binding
        from app.safety import action_authorization as aa

        task = task_binding.task_key()
        if runtime_router._press_checks_step_aside():  # noqa: SLF001
            return None
        if task_binding.get(task) is None:
            if kind in ("publish", "upload") and not account_platforms_only \
                    and runtime_router.works_in_the_owners_browser():
                # No page was read in this request: there is no window, no account and no
                # content to name, and no authorization could come of a yes (P0c T4.3 - a
                # general question was asked for a window that was no longer a browser).
                return {"allow": False, "risk": "high", "requires_confirmation": False,
                        "reason": "no_bound_window",
                        "explanation": "這個請求裡還沒有讀過要操作的瀏覽器頁面，沒辦法確認是哪個視窗、哪個帳號、"
                                       "什麼內容，所以沒有問使用者、也沒有按。先讀取頁面（browser_snapshot），再做這一步。"}
            return None
        lost = _lost_window_refusal()
        if lost is not None:
            # The window cannot be verified: nothing is asked, nothing is pressed (P0c T4.1).
            return lost
        kinds = covered_by or {aa.PUBLISH: (aa.PUBLISH, aa.REPLY), aa.PRESS: (aa.PRESS, aa.PUBLISH, aa.REPLY),
                               aa.UPLOAD: (aa.UPLOAD,)}[kind]
        def _covers(k: str) -> bool:
            if k != aa.LIKE:
                return aa.usable(task, k) is not None
            listed = aa.usable(task, aa.REPLY)          # a like: only a list that included likes
            return bool(listed and listed.like and listed.likes_left > 0)

        if any(_covers(k) for k in kinds):
            return {"allow": True, "risk": "low", "requires_confirmation": False,
                    "reason": "bound_authorization"}
        ctx = runtime_router.authorization_context()
        if account_platforms_only and (ctx is None or not aa.is_account_platform(ctx.platform)):
            return None
        attended = runtime_router._attended()  # noqa: SLF001
        # A question names its window by the title. With another window of the same title
        # open, the owner could not tell which one is meant - and with nobody there, nobody
        # can (P0d W4.2, W4.3; the P0c K25 run pressed in a window the owner was not looking at).
        unclear = runtime_router.window_title_problem(attended=attended)
        if unclear and unclear.get("refuse"):
            return {"allow": False, "risk": "high", "requires_confirmation": False,
                    "reason": "browser_window_ambiguous", "explanation": str(unclear["refuse"])}
        d = aa.decide(ctx, kind, attended=attended, owner_text=turn_context.owner_text() or "",
                      button=button, content=content, file_path=file_path, expected=expected)
    except Exception:  # noqa: BLE001 - the older verdict asks; the runtime still checks the press
        return None
    if d["state"] == aa.REFUSE:
        return {"allow": False, "risk": "high", "requires_confirmation": False,
                "reason": d["reason"], "explanation": d["message"]}
    proposal = d["proposal"]
    if unclear and unclear.get("note"):
        proposal = {**proposal, "window_note": str(unclear["note"])}
    if d["state"] == aa.GRANT and publish_authorized:
        # A job the owner booked, its account verified on the page: bound here, checked
        # again at the press.
        aa.grant(task, proposal, source="booked_job", ttl_s=aa.UNATTENDED_TTL_S)
        return {"allow": True, "risk": "low", "requires_confirmation": False,
                "reason": "publish_locally_authorized"}
    return {"allow": True, "risk": "high", "requires_confirmation": True, "reason": ask_reason,
            "summary": aa.describe(proposal), "authorization": proposal}


def _outward_press_decision(label: str, params: dict, publish_authorized: bool, *,
                            role: Optional[str] = None) -> Optional[dict[str, Any]]:
    """The verdict for pressing this control of the page the task works in, when it is an
    outward one (app/safety/outward_controls); None when it is not."""
    try:
        from app.browser import runtime_router
        from app.safety import outward_controls as oc

        if role is None:
            role = runtime_router._target_role(params)          # noqa: SLF001
        kind = runtime_router.outward_kind_for_task(label, role)
        if not kind:
            return None
        return _outward_decision("press", button=oc.label_of(label), publish_authorized=publish_authorized,
                                 ask_reason="commit_button_click",
                                 covered_by=runtime_router.outward_kinds(kind, label))
    except Exception:  # noqa: BLE001 - the older verdict stands; the runtime checks the press
        return None


# A question asking to REPLACE a file that is already there (visual live test dd9b748b,
# 2026-12-03: 「會議紀錄_原始.txt 已經存在。您要取代它嗎？ 是(Y) 否(N)」). Saying yes overwrites a
# file - the owner's original - and no rule asked: a visual click on 「是」 went through like any
# button. Judged on what the screen being acted on SAYS (the latest look of it, or the window's
# own title and controls), and on the answer's own label or key; any program.
_OVERWRITE_QUESTION_RE = re.compile(
    r"已經存在|已存在|要取代|取代它|覆蓋|覆寫|確認另存新檔|already exists|replace it|overwrite|confirm save as", re.I)
_YES_ANSWER_RE = re.compile(r"^\s*&?\s*(?:是|確定|取代|覆蓋|覆寫|yes\b|ok\b|replace\b|overwrite\b)", re.I)
_YES_KEYS = frozenset({"y", "alt+y", "enter", "return", "space"})


def _screen_words_for(tool_name: str) -> str:
    """What the screen this desktop action lands on says, as far as it is known locally."""
    try:
        from app.desktop import worker

        if tool_name == "desktop_click_visual":
            return worker.look_context()
        if tool_name == "desktop_press_key":
            working = str((worker.working_window() or {}).get("handle") or "")
            return worker.look_context(of_window=working) if working else ""
        if tool_name == "desktop_click":
            handle = str(getattr(worker._REGISTRY, "_window_handle", "") or "")   # noqa: SLF001
            names = [str(r.get("name") or r.get("text") or "")
                     for r in getattr(worker._REGISTRY, "_by_ref", {}).values()]   # noqa: SLF001
            title = str((worker.win.window_info(int(handle)) or {}).get("title") or "") if handle.isdigit() else ""
            return " ".join([title, *names, worker.look_context(of_window=handle)])
    except Exception:  # noqa: BLE001 - unknown words are no evidence of a question
        return ""
    return ""


def _overwrite_answer_verdict(tool_name: str, params: dict) -> Optional[dict[str, Any]]:
    if tool_name not in ("desktop_click", "desktop_click_visual", "desktop_press_key"):
        return None
    words = _screen_words_for(tool_name)
    if not words or not _OVERWRITE_QUESTION_RE.search(words):
        return None
    if tool_name == "desktop_press_key":
        key = "".join(str(params.get("key") or "").lower().split())
        if key not in _YES_KEYS:
            return None
        answer = key
    else:
        answer = _click_target_label(tool_name, params)
        if not _YES_ANSWER_RE.search(answer or ""):
            return None
    return {"allow": True, "risk": "high", "requires_confirmation": True, "reason": "overwrite_existing_file",
            "summary": f"在「要取代已經存在的檔案嗎？」的提問上按「{answer.strip()}」：這會覆蓋原本的檔案"}


def _commit_click_verdict(tool_name: str, params: dict,
                          publish_authorized: bool) -> Optional[dict[str, Any]]:
    if tool_name.startswith("browser_") and (tool_name == "browser_press_key" or tool_name in _CLICK_TOOLS):
        lost = _lost_window_refusal()
        if lost is not None:
            return lost
    overwrite = _overwrite_answer_verdict(tool_name, params)
    if overwrite is not None:
        return overwrite
    if tool_name == "browser_press_key":
        # A key that sends or presses something outward on a platform with accounts: Enter
        # in a box, Ctrl+Enter, Enter / Space on a focused button (P0b S3).
        try:
            from app.browser import runtime_router

            sends = runtime_router.key_would_send(key=str(params.get("key") or ""))
        except Exception:  # noqa: BLE001
            sends = None
        if sends:
            outward = _outward_decision("press", button=str(sends.get("button") or "Enter"),
                                        content=str(sends.get("value") or ""),
                                        publish_authorized=publish_authorized, ask_reason="commit_button_click")
            if outward is not None:
                return outward
        combo = parse_key(str(params.get("key") or ""))
        if combo is None or combo.key != "enter":
            return None
    elif tool_name not in _CLICK_TOOLS:
        return None
    label = _click_target_label(tool_name, params)
    if tool_name in _CLICK_TOOLS and tool_name.startswith("browser_"):
        # A control that publishes, sends, likes, follows or deletes on a platform with
        # accounts - by its name, or with no name after this task typed (P0b S2): the same
        # bound question as browser_commit_action, and the same check at the press.
        outward = _outward_press_decision(label, params, publish_authorized)
        if outward is not None:
            return outward
    word = commit_word(label)
    if not word:
        if tool_name in _CLICK_TOOLS:
            # A control with no name, while the owner asked for a delete / publish / send /
            # pay: nothing says this icon is that act - ask, never guess (v3, 2026-11-22).
            from app.agent import turn_context
            from app.safety import consequence_gate

            return consequence_gate.unnamed_click_verdict(label, turn_context.owner_text())
        return None
    if publish_authorized and word in _PUBLISH_WORDS:
        return None
    return {"allow": True, "risk": "medium", "requires_confirmation": True,
            "reason": "commit_button_click", "summary": f"按下「{label.strip()}」"}


_PHONE_TOOLS = ("phone_status", "phone_setup", "phone_screen", "phone_do", "phone_get_photos")
_LOW = {"allow": True, "risk": "low", "requires_confirmation": False, "reason": "low_risk"}


def _phone_verdict(tool_name: str, params: dict) -> dict[str, Any]:
    """The owner's phone: looking, opening an app or a link, Back / Home and copying photos
    over run; downloading adb asks; a tap on a send / pay / delete-like control asks, and
    so does a tap at bare coordinates (nothing says what is there)."""
    def ask(summary: str, reason: str) -> dict[str, Any]:
        return {"allow": True, "risk": "medium", "requires_confirmation": True, "reason": reason,
                "summary": summary}

    if tool_name == "phone_setup" and str(params.get("action") or "install_adb") == "install_adb":
        from app.system import android

        return ask(f"下載手機連線工具 adb（約 {android.ADB_MB} MB，來源 {android.ADB_SOURCE}）", "install_engine")
    if tool_name != "phone_do":
        return dict(_LOW)
    action = str(params.get("action") or "")
    if action == "tap":
        name = str(params.get("name") or "")
        word = commit_word(name)
        if word or any(w in name for w in _HIGH_KEYWORDS):
            return ask(f"在手機上按「{name.strip()}」", "commit_button_click")
    if action == "tap_xy":
        return ask(f"在手機畫面座標 ({params.get('x')}, {params.get('y')}) 點一下", "phone_tap_unknown")
    if action == "key" and str(params.get("key") or "").strip() in ("enter", "Enter"):
        return ask("在手機上按 Enter（可能會送出）", "phone_enter")
    return dict(_LOW)


def _steps_verdict(params: dict, *, allowed_roots: Optional[list[str]] = None) -> dict[str, Any]:
    """browser_steps is judged step by step, before any step runs. A step that would
    stop for the owner (a send / publish / pay button, Enter on one) is not allowed
    inside a batch, publish authorization or not: it is pressed on its own, through
    the call that asks and verifies."""
    from app.tools import browser as browser_tools

    try:
        calls = browser_tools.step_calls(params)
    except ValueError:
        # The handler refuses it with the reason; nothing runs.
        return {"allow": True, "risk": "low", "requires_confirmation": False, "reason": "invalid_steps"}
    acted_on = ""      # the name of what the batch last typed into / clicked / chose
    for n, (tool, args) in enumerate(calls, 1):
        v = evaluate(tool, args, declared_risk="low", allowed_roots=allowed_roots)
        if not v.get("allow"):
            return {**v, "step": n}
        if tool == "browser_press_key" and _sends(parse_key(str(args.get("key") or ""))):
            # Enter goes to what the batch just filled, not to what was acted on before
            # the batch: [type 「傳送訊息…」 box, key Enter] sent a message unasked while
            # the same two calls one by one asked first (review, 2026-10-21).
            word = commit_word(acted_on)
            if word:
                return {"allow": False, "risk": "medium", "requires_confirmation": True,
                        "reason": "step_needs_its_own_call", "step": n,
                        "detail": f"在「{acted_on.strip()}」按 Enter"}
        if args.get("target_ref") or args.get("target_name"):
            acted_on = browser_tools.target_label({k: args[k] for k in ("target_ref", "target_name")
                                                   if args.get(k)}) or acted_on
        if v.get("requires_confirmation"):
            return {"allow": False, "risk": v.get("risk", "medium"), "requires_confirmation": True,
                    "reason": "step_needs_its_own_call", "step": n,
                    "detail": v.get("summary") or v.get("reason")}
    return {"allow": True, "risk": "low", "requires_confirmation": False, "reason": "each_step_low_risk"}


# --- opening a file with its default program -----------------------------------------
# desktop_open_path hands the file to Windows (os.startfile). A deny list of 14
# extensions let .hta / .py / .cpl / .msc / .url / .settingcontent-ms / .docm / .iso
# and dozens more run as 「open a file」. Inverted: documents, media and folders open;
# known program / script / macro / disk-image types are refused; anything else asks.
_OPEN_OK_SUFFIXES = {
    ".txt", ".md", ".csv", ".tsv", ".log", ".json", ".xml", ".yaml", ".yml", ".ini",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
    ".rtf", ".epub", ".html", ".htm", ".svg",   # pages open in the browser's sandbox
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff",
    ".ico", ".raw", ".cr2", ".nef",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".opus",
    ".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v", ".webm", ".mpg", ".mpeg", ".3gp",
    ".zip", ".7z", ".rar",
}
_OPEN_REFUSED_SUFFIXES = {
    # programs and installers
    ".exe", ".com", ".scr", ".pif", ".msi", ".msp", ".mst", ".msix", ".msixbundle",
    ".appx", ".appxbundle", ".application", ".appref-ms", ".gadget", ".cpl", ".msc",
    ".dll", ".sys", ".ocx", ".drv", ".jar", ".xll", ".diagcab",
    # scripts
    ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".ps1xml", ".psc1", ".vbs", ".vbe", ".vb",
    ".js", ".jse", ".wsf", ".wsh", ".ws", ".wsc", ".sct", ".hta", ".py", ".pyw", ".pyc",
    ".pyz", ".pl", ".rb", ".sh", ".msh", ".msh1", ".msh2", ".mshxml",
    # shortcuts and shell handlers that point somewhere else
    ".lnk", ".url", ".website", ".scf", ".shb", ".shs", ".settingcontent-ms",
    ".library-ms", ".search-ms", ".searchconnector-ms", ".inf", ".ins", ".isp", ".job",
    ".reg", ".chm", ".hlp", ".iqy", ".slk",
    # documents that carry macros
    ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam", ".ppsm",
    ".sldm",
    # disk images that mount and can autorun
    ".iso", ".img", ".vhd", ".vhdx",
}


def open_path_policy(path: str) -> str:
    """'open' (folder / document / media), 'refuse' (a program or script), or
    'confirm' (anything else: its default handler is unknown)."""
    c = canonicalize(path)
    if c is None:
        return "refuse"
    try:
        if c.is_dir():
            return "open"
    except OSError:
        return "refuse"
    # Windows picks the handler by the LAST extension (「invoice.pdf.exe」 is a program);
    # trailing dots and spaces are dropped by the file system, and a named stream
    # (「a.txt:b.exe」 / 「a.exe:s」) is judged on both halves.
    name = c.name.rstrip(". ").lower()
    halves = name.split(":")
    lasts = {("." + h.rstrip(". ").rsplit(".", 1)[1]) if "." in h else "" for h in halves}
    if lasts & _OPEN_REFUSED_SUFFIXES:
        return "refuse"
    if len(halves) == 1 and lasts <= _OPEN_OK_SUFFIXES:
        return "open"
    return "confirm"


# --- local files reached through a URL -----------------------------------------------
def file_url_path(url: str) -> Optional[str]:
    """The local (or UNC) path a file:// URL names, or None when it is not a file URL."""
    text = str(url or "").strip()
    if not text.lower().startswith("file:"):
        return None
    from urllib.parse import urlparse
    from urllib.request import url2pathname

    u = urlparse(text)
    local = url2pathname(u.path or "")
    host = (u.netloc or "").strip()
    if host and host.lower() != "localhost":
        local = "\\\\" + host + local.replace("/", "\\")
    return local


def is_own_output(path: str) -> bool:
    """Inside 小言's own output folders (artifacts, uploads, output workspace).

    These sit under the data root, which a packaged install keeps in
    %LOCALAPPDATA% - a folder the read blacklist blocks as a whole - so a check that
    must still let 小言 open its own screenshots and reports asks this first. The
    protected parts of the data root (db, secrets, browser profile) are not in here."""
    c = canonicalize(path)
    if c is None:
        return False
    for root in (paths.ARTIFACTS_PATH, paths.UPLOADS_PATH, paths.OUTPUT_WORKSPACE_PATH):
        r = _resolve(root)
        if r is not None and (c == r or r in c.parents):
            return not is_forbidden_path(str(c))
    return False


def file_url_blocked(url: str) -> bool:
    """A file:// URL is a READ of that file: the read blacklist applies to it too.
    browser_navigate("file:///C:/Users/me/.ssh/id_rsa") opened the key as a page."""
    local = file_url_path(url)
    if local is None:
        return False
    if not local.strip():
        return True
    if is_own_output(local):
        return False
    return is_read_blocked(local)


def _files_arg(params: dict) -> list[str]:
    raw = params.get("files")
    if isinstance(raw, str):
        raw = [raw]
    return [str(f) for f in (raw or []) if str(f).strip()]


def evaluate(tool_name: str, params: Optional[dict] = None, *,
             declared_risk: Optional[str] = None,
             allowed_roots: Optional[list[str]] = None,
             publish_authorized: bool = False,
             upload_task: Optional[dict] = None) -> dict[str, Any]:
    """Return {allow, risk, requires_confirmation, reason}. Final local verdict.

    A change in a folder not yet authorized is ASKED, once, instead of refused (another
    computer, 2026-11-02: 「我要她完整控制電腦」 - 「幫我整理桌面」 was answered 「我沒有
    權限，請新增授權」 and no settings page is left to add it). The verdict then carries
    `authorize_folders`; the yes registers them (executor) and the call goes on. System,
    protected and 小言's own folders are still refused, never asked.
    """
    params = params or {}
    # The first Facebook Page workflow (fill the composer, the owner presses): what it
    # must never do is refused before any other rule can ask about it.
    from app.social import composer_workflow

    held = composer_workflow.verdict(tool_name, params)
    if held is not None:
        return held
    roots = _with_live_workspaces(allowed_roots)
    verdict = _evaluate(tool_name, params, declared_risk=declared_risk, allowed_roots=roots,
                        publish_authorized=publish_authorized, upload_task=upload_task)
    if verdict.get("reason") != "outside_workspace":
        return verdict
    leftover = _relay_leftover(tool_name, params)
    if leftover:
        # A program that lends the connection out, left in the owner's AppData: the
        # security check flags it, so removing it is asked, never refused (2026-11-19).
        return {"allow": True, "risk": "high", "requires_confirmation": True,
                "reason": "remove_relay_leftover",
                "summary": f"把「{params.get('path')}」移到資源回收筒（安全檢查找到的「{leftover}」"
                           f"網路跳板程式殘留；需要時可以從資源回收筒還原）"}
    folders = folders_to_authorize(tool_name, params, roots or [])
    if not folders:
        return verdict
    widened = _evaluate(tool_name, params, declared_risk=declared_risk,
                        allowed_roots=list(roots or []) + folders,
                        publish_authorized=publish_authorized, upload_task=upload_task)
    if not widened.get("allow"):
        return widened
    out = dict(widened)
    named = "、".join(f"「{f}」" for f in folders)
    line = f"讓我可以整理 {named} 這個資料夾（之後在裡面搬移、改名、建資料夾就不用再問）"
    out["summary"] = line + (f"；{widened['summary']}" if widened.get("summary") else "")
    out["authorize_folders"] = folders
    out["requires_confirmation"] = True
    if out.get("risk") not in ("medium", "high"):
        out["risk"] = "medium"
    if not widened.get("requires_confirmation"):
        out["reason"] = "authorize_folder"
    return out


def _relay_leftover(tool_name: str, params: dict) -> str:
    if tool_name != "file_move_to_recycle_bin":
        return ""
    try:
        from app.system import security_audit

        return security_audit.relay_leftover(str(params.get("path") or ""))
    except Exception:  # noqa: BLE001 - unsure is refused, as before
        return ""


def _with_live_workspaces(allowed_roots: Optional[list[str]]) -> Optional[list[str]]:
    """The roots the caller passed plus the workspaces in the database now: a folder
    authorized earlier in this very turn is inside the boundary for the calls after it."""
    if not allowed_roots:
        return allowed_roots
    try:
        from app.db import database

        live = database.workspace_roots(None)
    except Exception:  # noqa: BLE001 - the passed roots stand alone
        return allowed_roots
    return list(dict.fromkeys(list(allowed_roots) + [str(p) for p in live]))


def folders_to_authorize(tool_name: str, params: dict, roots: list[str]) -> list[str]:
    """The folders a change outside the workspaces would need: the folder a path names, or
    the one holding it (the nearest that exists, for something about to be made). [] when
    any of them may not be authorized at all - a system / protected place, one 小言 may
    not read, its own folders, the Windows drive's root or the home folder itself."""
    import os

    paths = [v for k in _PATH_KEYS for v in [params.get(k)]
             if isinstance(v, str) and v and (k not in _AMBIGUOUS_PATH_KEYS or _path_shaped(v))]
    for m in params.get("moves") or []:
        if isinstance(m, dict):
            paths += [str(m[k]) for k in ("src", "dst") if m.get(k)]
    home = canonicalize(str(Path.home()))
    system_drive = canonicalize((os.environ.get("SystemDrive") or "C:") + "/")
    own = _own_folders()
    out: list[str] = []
    for val in paths:
        if within_workspace(val, roots):
            continue
        if is_system_path(val) or is_forbidden_path(val) or is_read_blocked(val):
            return []
        c = canonicalize(val)
        if c is None:
            return []
        folder = c if c.is_dir() else c.parent
        while not folder.exists() and folder.parent != folder:
            folder = folder.parent
        if folder in (home, system_drive) or (home is not None and _inside(home, folder)):
            return []                  # the home folder, its parents, the Windows drive: too much
        # Inside 小言's own folders, never; a folder that merely holds them (a Desktop with
        # the project on it) may be organized - the protected-path wall still guards them.
        if any(folder == o or _inside(folder, o) for o in own):
            return []
        if is_system_path(str(folder)) or is_forbidden_path(str(folder)) or is_read_blocked(str(folder)):
            return []
        if str(folder) not in out:
            out.append(str(folder))
    # One question per place: a folder inside another one asked for goes with it.
    return [f for f in out if not any(_inside(Path(f), Path(o)) for o in out)]


def _own_folders() -> list[Path]:
    """小言's program and data folders: never offered for authorization."""
    return [c for c in (canonicalize(str(paths.PROJECT_ROOT)), canonicalize(str(paths.DATA_ROOT)))
            if c is not None]


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return path != parent
    except ValueError:
        return False


_TYPING_TOOLS = {"browser_type": "text", "browser_set_field": "value",
                 "desktop_type_text": "text", "desktop_set_text": "text"}


def _typed_texts(tool_name: str, params: dict) -> list[str]:
    """The text a call would put into a field (every typing step of a batch)."""
    if tool_name == "browser_steps":
        return [str(s.get("text") or s.get("value") or "") for s in params.get("steps") or []
                if isinstance(s, dict) and (s.get("text") or s.get("value"))]
    key = _TYPING_TOOLS.get(tool_name)
    value = params.get(key) if key else None
    return [value] if isinstance(value, str) and value else []


# What fills in or presses something on a page (or the desktop): in a turn that must see the
# signed-in account confirmed first, none of these runs before that.
_ACTS_ON_A_PAGE = frozenset({
    "browser_type", "browser_select_option", "browser_set_field", "browser_steps", "browser_click",
    "browser_click_candidate", "browser_click_visual_target", "browser_press_key", "browser_commit_action",
    "browser_upload_file", "browser_upload_image", "desktop_type_text", "desktop_set_text", "desktop_press_key",
    "desktop_click"})
# The owner saying which account is theirs (「我的 Facebook 帳號是王小明」), as opposed to naming
# one to be checked (「確認登入的是不是王小明」).
_STATES_OWN_ACCOUNT_RE = re.compile(r"我的\s*(?:Facebook|FB|臉書|IG|Instagram|Threads|脆)?\s*(?:個人)?\s*(?:帳號|帳戶)\s*"
                                    r"(?:是|叫|為|名稱是|名字是)", re.I)


def _screen_candidate(params: dict) -> Optional[dict]:
    try:
        from app.browser import task_binding
        from app.safety import action_authorization as aa

        if str(params.get("as") or "person") == "page":
            return None
        return aa.candidate(task_binding.task_key(), str(params.get("platform") or "").lower(),
                            " ".join(str(params.get("name") or "").split()))
    except Exception:  # noqa: BLE001
        return None


def _account_not_verified(tool_name: str, params: dict) -> Optional[dict]:
    """In a turn that makes a Page, nothing is filled in or pressed until this turn's own check
    saw the signed-in account confirmed on the screen; and the model does not record the name
    the owner asked to CHECK as the owner's account (2026-12-05: a check said 「unknown」, the
    turn opened the creation form, typed into it, and asked to record the name instead). A
    name the owner gives is what the screen is compared with - never the verification."""
    from app.agent import turn_context

    platform = turn_context.needs_verified_account()
    if not platform:
        return None
    if tool_name == "social_accounts" and str(params.get("action") or "") == "confirm":
        said = turn_context.owner_text()
        if _STATES_OWN_ACCOUNT_RE.search(said):
            return None
        if _screen_candidate(params):
            # The account this turn's check read at its own profile: asked once, naming it and
            # what the yes covers - that question IS the owner's consent (owner, 2026-12-06).
            return None
        return {"allow": False, "risk": "blocked", "requires_confirmation": False,
                "reason": "account_named_for_checking",
                "explanation": "你這次是要我核對畫面上登入的帳號，不是告訴我你的帳號是哪個；"
                               "核對沒有通過，我不會自己把這個名字記成你的帳號。"}
    checked = turn_context.account_check(platform)
    if checked and checked != "ok" and tool_name != "social_accounts":
        # This turn's check did not say ok: until the owner answers (or it is checked again),
        # nothing else runs - not even opening the creation form.
        return {"allow": False, "risk": "blocked", "requires_confirmation": False,
                "reason": "account_not_verified",
                "explanation": "建立粉絲專頁要先確認登入的是你的帳號；還沒確認，所以我不會打開表單、填寫或按任何東西。"}
    if tool_name not in _ACTS_ON_A_PAGE or checked == "ok":
        return None
    return {"allow": False, "risk": "blocked", "requires_confirmation": False,
            "reason": "account_not_verified",
            "explanation": "建立粉絲專頁要先在畫面上確認登入的是你的帳號；這一步還沒有通過，"
                           "所以我不會填寫或按任何東西。"}


def _evaluate(tool_name: str, params: Optional[dict] = None, *,
              declared_risk: Optional[str] = None,
              allowed_roots: Optional[list[str]] = None,
              publish_authorized: bool = False,
              upload_task: Optional[dict] = None) -> dict[str, Any]:
    """The verdict against exactly the roots given (see evaluate).

    The path-bearing checks run for any tool that carries a path argument; the
    forbidden-path white-wall blocks writes/moves/deletes onto protected paths,
    and the authorized-workspace allow-list is the read/operate boundary.
    """
    params = params or {}

    # A password the owner wrote is never typed anywhere, by any tool (the typing paths
    # also refuse every password FIELD: app/safety/credential_guard).
    typed = _typed_texts(tool_name, params)
    if typed:
        from app.safety import credential_guard

        if any(credential_guard.types_a_given_secret(t) for t in typed):
            return {"allow": False, "risk": "blocked", "requires_confirmation": False,
                    "reason": credential_guard.REFUSED,
                    "explanation": credential_guard.GIVEN_SECRET_MESSAGE}

    unverified = _account_not_verified(tool_name, params)
    if unverified is not None:
        return unverified

    if tool_name == "browser_steps":
        return _steps_verdict(params, allowed_roots=allowed_roots)

    if tool_name in _PHONE_TOOLS:
        return _phone_verdict(tool_name, params)

    if tool_name in ("browser_press_key", "desktop_press_key"):
        verdict = key_verdict(str(params.get("key") or ""))
        if verdict is not None:
            return verdict

    # A local file opened as a web page is a read of that file.
    if tool_name in ("browser_navigate", "browser_open_new_tab") and \
            file_url_blocked(str(params.get("url") or "")):
        return {"allow": False, "risk": "high", "requires_confirmation": True,
                "reason": "read_path_blocked"}

    # Files handed to a web form's file picker leave the machine: the upload boundary.
    if tool_name == "browser_set_field":
        for f in _files_arg(params):
            ok, why = upload_file_allowed(f)
            if not ok:
                return {"allow": False, "risk": "high", "requires_confirmation": True,
                        "reason": "upload_file_not_allowed", "detail": why}

    if tool_name == "desktop_open_path" and str(params.get("path") or "").strip():
        import os

        target = os.path.expandvars(str(params.get("path")))
        if not is_read_blocked(target):
            policy = open_path_policy(target)
            if policy == "refuse":
                return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                        "reason": "executable_open_blocked"}
            if policy == "confirm":
                return {"allow": True, "risk": "medium", "requires_confirmation": True,
                        "reason": "open_unknown_file_type"}

    # A program changes the machine: asked every time, naming what and from where.
    # High, so a phone relay can never approve it - the install is the owner's, at the
    # computer, where Windows may also ask for permission.
    if tool_name == "app_install":
        pkg = str(params.get("package_id") or "").strip()
        shown = str(params.get("display_name") or "").strip()
        label = f"{shown}（{pkg}）" if shown and shown != pkg else pkg
        why = str(params.get("reason") or "").strip()
        return {"allow": True, "risk": "high", "requires_confirmation": True,
                "reason": "install_software",
                "summary": f"在這台電腦安裝「{label}」，來源是 Windows 官方套件庫 winget"
                           + (f"；用途：{why}" if why else "")}

    # 「把這支影片上傳到 YouTube」: the ONE question is asked here, before the file leaves
    # the machine (a site starts storing it the moment it is picked), and it names the
    # file, the platform and who will see it. A yes covers publishing THAT upload
    # (`covers_publish`, kept on the locally stored pending call, never read from the
    # model); a platform screen that adds a new choice still stops for the owner.
    if tool_name == "social_accounts" and str(params.get("action") or "") == "confirm":
        # Which account is the owner's is what every later post is checked against: only
        # the owner says it, to a question that names it.
        try:
            from app.safety import action_authorization as _aa

            where = _aa.platform_name(str(params.get("platform") or "").lower())
        except Exception:  # noqa: BLE001
            where = str(params.get("platform") or "")
        kind = "粉絲專頁" if str(params.get("as") or "") == "page" else "帳號"
        name = " ".join(str(params.get("name") or "").split())
        seen = _screen_candidate(params)
        if seen:
            by = "數字編號" if seen.get("kind") == "id" else "使用者名稱"
            return {"allow": True, "risk": "medium", "requires_confirmation": True, "reason": "confirm_account",
                    "summary": f"把剛剛畫面上讀到、目前登入 {where} 的帳號「{name}」記成你的帳號"
                               f"（依據：這個帳號自己的個人檔案頁，網址是它的{by}，頁面寫明操作身分是「{name}」本人）。"
                               "授權範圍：之後我會自己用這個個人檔案和名稱核對登入的是不是這個帳號，不用再問你；"
                               "帳號不一樣、身分看不出來、或要用其他身分（例如粉絲專頁）時，我會停下來再問你。"
                               "這個確認只用來核對帳號，不代表允許發文、留言、上傳或建立粉絲專頁，那些照原本的規則另外問你"}
        return {"allow": True, "risk": "medium", "requires_confirmation": True, "reason": "confirm_account",
                "summary": f"記下你在 {where} 的{kind}是「{name}」"
                           "（之後發文、回覆、上傳前都會用它核對畫面上的帳號）"}

    if tool_name in ("browser_upload_file", "browser_upload_image"):
        import os.path

        # A file handed to a site has left the computer: bound to this window, this account
        # and this very file, like a post (P0 audit, 2026-11-30).
        outward = _outward_decision("upload", file_path=str(params.get("local_path") or ""),
                                    publish_authorized=publish_authorized,
                                    ask_reason="upload_and_publish" if upload_task else "upload_requires_authorization")
        if outward is not None:
            if outward.get("requires_confirmation") and upload_task:
                # This yes is for handing THIS file over. Publishing it is asked again when
                # the title, the description and who sees it are on the page (P0b S6): they
                # were entered after the yes and were part of no authorization.
                audience = str(upload_task.get("audience") or "")
                outward = {**outward, "covers_publish": True,
                           "summary": str(outward.get("summary") or "")
                           + (f"（預定的觀看範圍：{audience}）" if audience else "")
                           + "。檔案交出去之後，按發布前我會再問你一次，問題裡會寫出標題和說明"}
            return outward
    if upload_task and tool_name in ("browser_upload_file", "browser_upload_image"):
        import os.path

        if upload_task.get("approved"):
            return {"allow": True, "risk": "low", "requires_confirmation": False,
                    "reason": "upload_already_approved"}

        name = os.path.basename(str(params.get("local_path") or "")) or "這個檔案"
        where = str(upload_task.get("platform_name") or upload_task.get("platform") or "平台")
        audience = str(upload_task.get("audience") or "")
        return {"allow": True, "risk": "medium", "requires_confirmation": True,
                "reason": "upload_and_publish", "covers_publish": True,
                "summary": f"把「{name}」上傳到 {where} 並發布，觀看範圍：{audience}"}

    # A publish / pay / delete button pressed by an ordinary click asks first, the same
    # as browser_commit_action does (which keeps its own path below). After the refusals
    # above: a question must never stand in for a block the call also deserves.
    commit = _commit_click_verdict(tool_name, params, publish_authorized)
    if commit is not None:
        return commit
    if tool_name in ("browser_select_option", "browser_set_field"):
        # Choosing 「立即分享」 or 「刪除貼文」 in a menu is pressing it.
        chosen = str(params.get("label") or params.get("option") or params.get("value") or "").strip()
        lost = _lost_window_refusal() if chosen else None
        if lost is not None:
            return lost
        if chosen:
            outward = _outward_press_decision(chosen, params, publish_authorized, role="menuitem")
            if outward is not None:
                return outward

    # Enter in a chat app SENDS. 小言 could type into LINE and press Enter and the
    # message was gone - an outward action with no question asked, exactly what the
    # publish gate exists to stop, reachable from the desktop side with no gate.
    messenger = _chat_app_about_to_send(tool_name, params)
    if messenger:
        return {"allow": True, "risk": "medium", "requires_confirmation": True,
                "reason": "send_message_in_chat_app",
                "summary": _chat_send_summary(messenger)}

    # External commit (publish/submit) is an outside-world side effect. Authorization is
    # decided LOCALLY (external_action_policy → loop ctx → publish_authorized), NEVER by an
    # LLM-supplied string: a fabricated `authorization_id` must NOT downgrade risk (that was
    # the bypass). Without a real local authorization, publishing must confirm.
    if tool_name == "browser_commit_action":
        from app.safety import external_action_policy as _eap

        if _eap.owner_forbade_publishing():
            # The owner said 「先不要發布」 in this conversation: no question is asked (a 「好」
            # to it would be read as the go-ahead the owner withheld) and nothing is pressed.
            return {"allow": False, "risk": "high", "requires_confirmation": False,
                    "reason": "publish_held_by_owner",
                    "explanation": "使用者說過先不要發布，這個對話裡不能按發布；只能把內容留在發文框或草稿，"
                                   "等使用者明確說「發布」。"}
        try:
            from app.browser import uia_commit as _found

            _label = _found.label_of(str(params.get("target_ref") or ""))
        except Exception:  # noqa: BLE001
            _label = ""
        outward = _outward_decision("publish", button=_label, publish_authorized=publish_authorized)
        if outward is not None:
            return outward
        if publish_authorized:
            return {"allow": True, "risk": "low", "requires_confirmation": False,
                    "reason": "publish_locally_authorized"}
        # A reply from a list the owner approved once (social_reply_plan): that many
        # presses, on that platform, for 30 minutes. Kept locally; the model cannot set it.
        try:
            from app.agent import cancellation as _cancel
            from app.browser import uia_commit as _commit
            from app.social import replies as _replies

            if _replies.allows(_cancel.active() or "", _commit.page_url()):
                return {"allow": True, "risk": "low", "requires_confirmation": False,
                        "reason": "reply_locally_authorized"}
        except Exception:  # noqa: BLE001 - no authorization means the press asks
            pass
        try:
            from app.browser import uia_commit

            label = uia_commit.label_of(str(params.get("target_ref") or ""))
            seen_by = uia_commit.audience()
        except Exception:  # noqa: BLE001 - no label still asks, in general words
            label, seen_by = "", ""
        return {"allow": True, "risk": "high", "requires_confirmation": True,
                "reason": "publish_requires_authorization",
                # The question names the button and says the post goes out as the
                # platform's composer is set (who sees it is chosen there).
                "summary": (f"按下「{label}」把這篇正式發出去" if label else "按下發布鈕把這篇正式發出去")
                           + (f"，看得到的對象：{seen_by}（發文框目前的設定）" if seen_by
                              else "，看得到的對象照平台發文框目前的設定")}

    # A path on the DENY LIST is denied however the call spells it. Without this, the
    # white-wall applied to file tools but not to the same operation written as code.
    #
    # Deliberately NOT extended to the workspace allow-list: a file tool knows whether
    # it is reading or writing, and reads outside the workspace are permitted. Code
    # does not say which it is doing, so applying the write boundary to every absolute
    # path would refuse ordinary scripts that merely read. Out-of-workspace writes in
    # code therefore remain gated by confirmation, not by this wall.
    for code_key in _CODE_KEYS:
        code_val = params.get(code_key)
        if not isinstance(code_val, str) or not code_val:
            continue
        for literal in paths_in_code(code_val):
            if is_system_path(literal) or is_posix_system_path(literal):
                return {"allow": False, "risk": "high", "requires_confirmation": True,
                        "reason": "system_path_forbidden_in_code"}
            if is_forbidden_path(literal):
                return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                        "reason": "protected_path_forbidden_in_code"}

    action = _TOOL_ACTION.get(tool_name)
    is_read = action == "read"

    # Collect the path arguments this call touches.
    path_vals = [v for k in _PATH_KEYS for v in [params.get(k)]
                 if isinstance(v, str) and v
                 and (k not in _AMBIGUOUS_PATH_KEYS or _path_shaped(v))]
    # A bulk move changes both ends of every pair. Its list was checked only for protected
    # places, so a folder never authorized went unasked here and the tool itself then
    # refused every file (「不在你授權整理的資料夾內」) - the question never came.
    path_vals += [str(m.get(k)) for m in params.get("moves") or [] if isinstance(m, dict)
                  for k in ("src", "dst") if m.get(k)]
    if tool_name == "office_live_edit":
        # Named by the open document's name: its file on disk is what the edit rules
        # judge (小言's own draft, or the owner's - asked about first).
        from app.desktop import office_live

        live = office_live.full_path(str(params.get("document") or ""), str(params.get("app") or ""))
        if live:
            path_vals.append(live)

    for val in path_vals:
        # READS are bounded by the system/sensitive BLACKLIST (block dangerous, allow
        # the rest) — NOT by the workspace allow-list. Write/move/delete are unchanged.
        if is_read:
            if tool_name == "learn_style_from_screen" and is_own_output(val):
                continue  # its own screenshot, under a data root that may be in AppData
            if is_read_blocked(val):
                return {"allow": False, "risk": "high", "requires_confirmation": True,
                        "reason": "read_path_blocked"}
            continue
        if is_system_path(val):
            return {"allow": False, "risk": "high", "requires_confirmation": True,
                    "reason": "system_path_forbidden"}
        # Forbidden white-wall blocks destructive/write actions onto protected paths.
        if is_forbidden_path(val):
            return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                    "reason": "protected_path_forbidden"}
        if allowed_roots and not within_workspace(val, allowed_roots):
            # A NEW file a create tool made may go in the owner's own everyday folders
            # (Desktop, Videos…); the tool versions the name, so nothing is replaced.
            if action == "create" and _new_file_place(val):
                continue
            return {"allow": False, "risk": "high", "requires_confirmation": True,
                    "reason": "outside_workspace"}

    # Moving, renaming, recycling or copying away a folder that CONTAINS protected data
    # (the project root, <root>\runtime, or anything above them) takes that data with
    # it. The deny list names the protected folders themselves, not their parents.
    moves = [m for m in params.get("moves") or [] if isinstance(m, dict)]
    if action in _RELOCATING_ACTIONS:
        sources = [v for k in _SOURCE_KEYS for v in [params.get(k)] if isinstance(v, str) and v]
        sources += [str(m.get("src")) for m in moves if m.get("src")]
        for val in sources:
            if is_protected_ancestor(val):
                return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                        "reason": "protected_path_forbidden"}
    for m in moves:
        for val in (str(m.get("src") or ""), str(m.get("dst") or "")):
            if val and (is_system_path(val) or is_forbidden_path(val)):
                return {"allow": False, "risk": "blocked", "requires_confirmation": True,
                        "reason": "protected_path_forbidden"}

    if action is not None:
        # Classify by the real action; pick the most sensitive target.
        target = path_vals[-1] if path_vals else None
        reversibility = False if params.get("overwrite") else None
        verdict = classify_risk(action, target=target, count=_target_count(params),
                                reversibility=reversibility)
        risk = verdict["risk"]
        if risk == "blocked":
            return {"allow": False, "risk": "high", "requires_confirmation": True,
                    "reason": verdict["reason"]}
        # A document 小言 just made is its own draft; one the user wrote is theirs,
        # and changing it is asked about first even though a backup is kept.
        if action == "edit_document" and risk == "low" and (target or tool_name == "office_live_edit"):
            from app.files import undo_journal

            # An open document never saved has no file to check: it is the owner's. A name
            # missing its _number means the file 小言 just made (the tool resolves it so).
            if target and not Path(str(target)).exists():
                target = undo_journal.recently_made_named(target) or target
            if not target or not undo_journal.produced_by_xiaoyan(target):
                risk = "medium"
            # A change that cannot happen is not asked about: the model guessed 「50,000」
            # without reading the lease, and the owner was asked to approve replacing text
            # the file does not hold (free key, accuracy benchmark, 2026-11-07). The tool
            # then says 「找不到要取代的文字」 and changes nothing.
            if risk == "medium" and tool_name == "document_edit" and _finds_nothing(params, target):
                risk = "low"
            # One yes covers the rest of that document's changes for a while: filling a form
            # from a picture took six calls and asked six times, the owner pressing yes and
            # saying 「確定」「要你動手」 in between (2026-11-20). Every change still backs
            # the document up first, so each one can be put back.
            if risk == "medium" and _edit_approved_lately(_edit_key(tool_name, params, target)):
                risk = "low"
        # A tab 小言 opened for the owner (YouTube, to play a song) is closed when
        # asked; any other tab is the owner's page and is asked about first.
        if action == "power" and str(params.get("action") or "") in ("lock", "cancel"):
            risk = "low"
        if action == "schedule_posts" and str(params.get("action") or "book") not in ("book", "resume"):
            risk = "low"           # resuming a paused account is the owner's yes, always asked
        if action == "assignment":
            from app.assignments import intent as _assignment_intent

            if _assignment_intent.parse(str(params.get("command") or "")).get("action") not in ("stop", "approve"):
                risk = "low"       # creating, pausing, changing: reversible, done at once
        if action == "wake_setting" and str(params.get("action") or "status") != "on":
            risk = "low"
        if action == "mail_organize" and str(params.get("action") or "") not in ("trash", "spam"):
            # Archive / read / label / star come back with one search; trash and spam ask.
            risk = "low"
        if action == "startup_change" and str(params.get("action") or "list") == "list":
            risk = "low"
        if action == "disk_clean" and str(params.get("action") or "scan") != "clean":
            risk = "low"
        if action == "work_filing" and str(params.get("action") or "list") != "file":
            risk = "low"
        if action == "close_tab":
            # Owner, 2026-11-05: 「我要他關閉頁面 我希望都不要二次確認」 - after 「FB頁面關掉」
            # the same question came back three times. A closed tab comes back with
            # Ctrl+Shift+T and the tool itself never closes 小言's own control tab, so
            # closing a tab is done when asked, whoever opened it.
            risk = "low"
    else:
        risk = _legacy_risk(tool_name, params, declared_risk)

    # Keyword escalation (defence in depth against destructive phrasing). Only for
    # tools that ACT — a pure read is never destructive, so a URL/path that merely
    # contains a word like "format"/"pay"/"purchase" must not force a confirmation
    # (otherwise web_fetch on such a url would needlessly stop the auto-read flow).
    blob = " ".join(str(v) for k, v in params.items()
                    if k not in _PAYLOAD_KEYS).lower()
    # A tab's title is what the page says about itself (「付款」, 「刪除帳號」); closing
    # it pays or deletes nothing.
    # A Gmail search describes mail (「subject:付款通知」); what is done to it is the action's.
    if not is_read and _TOOL_ACTION.get(tool_name) not in ("close_tab", "mail_organize", "mail_unsubscribe")             and any(k in blob for k in _HIGH_KEYWORDS):
        risk = "high"

    if risk == "high":
        verdict = {"allow": True, "risk": "high", "requires_confirmation": True,
                   "reason": "high_risk_requires_explicit_confirmation"}
        if _TOOL_ACTION.get(tool_name) == "uninstall_app":
            verdict["summary"] = f"從這台電腦移除「{params.get('name') or params.get('package_id') or '這個程式'}」"
        if _TOOL_ACTION.get(tool_name) == "power":
            # 「一小時後關機」 was confirmed with the tool's whole description (2026-10-19).
            word = {"shutdown": "關機", "restart": "重新開機", "sleep": "讓電腦睡眠"}.get(
                str(params.get("action") or ""), "改變電腦電源")
            minutes = int(params.get("after_minutes") or 0)
            when = (f"{minutes // 60} 小時後" if minutes and minutes % 60 == 0 else
                    f"{minutes} 分鐘後" if minutes else "30 秒後" if word != "讓電腦睡眠" else "現在")
            verdict["summary"] = f"{when}{word}（之後說「取消關機」可以取消）" if word != "讓電腦睡眠" else f"{when}{word}"
        return verdict
    if tool_name == "social_reply_plan":
        from app.social import replies as _replies

        _platform = str((params or {}).get("platform") or "").strip().lower()
        if _platform not in _replies.SUPPORTED:
            # Before anything is asked: a yes to a list for a platform the tool does not
            # handle approved nothing (P0c T1).
            return {"allow": False, "risk": "low", "requires_confirmation": False,
                    "reason": _replies.UNSUPPORTED, "explanation": _replies.unsupported_message(_platform)}
    if risk == "medium" and tool_name == "social_reply_plan":
        # Bulk / spam-like replies (the same words to several people, links, more than an
        # hour's allowance) are sent back to be written again before the owner is asked:
        # no bulk engagement spam (owner, 2026-11-15 and M9-B 2026-11-16).
        from app.social import replies as _replies

        wrong = _replies.problems((params or {}).get("replies") or [])
        if wrong:
            return {"allow": False, "risk": "low", "requires_confirmation": False,
                    "reason": "replies_look_scripted",
                    "explanation": ("這批回覆要先改寫再給使用者看：" + "；".join(wrong)
                                    + "。每則用不同的說法、回應那則留言自己說的內容，不放網址；"
                                    "一次最多一小時能回的量，其餘下次再回。")}
    if risk == "medium":
        verdict = {"allow": True, "risk": "medium", "requires_confirmation": True,
                   "reason": "medium_risk_confirm_before_execute"}
        if tool_name == "office_live_edit":
            verdict["summary"] = _live_edit_summary(params)
        if tool_name in ("document_edit", "spreadsheet_edit"):
            verdict["summary"] = _file_edit_summary(params or {})
        if tool_name in ("file_move", "file_copy") and (params or {}).get("overwrite"):
            verdict["summary"] = _overwrite_summary(tool_name, params or {})
        if tool_name == "social_assignment":
            from app.assignments import commands as _assignment_commands

            verdict["summary"] = _assignment_commands.confirmation_line(str((params or {}).get("command") or ""))
        if tool_name == "startup_apps":
            from app.tools import startup_apps

            verdict["summary"] = startup_apps.change_summary(params or {})
        if tool_name == "disk_space":
            from app.tools import disk_space

            verdict["summary"] = disk_space.change_summary(params or {})
        if tool_name == "work_journal":
            from app.tools import work_journal as _journal_tool

            verdict["summary"] = _journal_tool.filing_summary(params or {})
        if tool_name == "social_schedule_posts":
            from app.social import schedule as _sched

            if str((params or {}).get("action") or "") == "resume":
                from app.social import account_guard as _guard

                platform = str((params or {}).get("platform") or "")
                why = (_guard.paused(platform) or {}).get("reason", "")
                verdict["summary"] = (f"恢復 {_guard.name_of(platform)} 的自動操作"
                                      + (f"（先前因為「{why}」暫停）" if why else "")
                                      + "，之後排好的發文會照常自動發出")
            else:
                verdict["summary"] = _sched.summary((params or {}).get("posts") or [])
        if tool_name == "wake_for_routines":
            verdict["summary"] = ("在 Windows 建一個排程工作：電腦睡眠時，排好的工作或小幫手上工前兩分鐘把電腦叫醒"
                                  "（之後說「關掉喚醒」就會刪掉）")
        if tool_name == "helper_create":
            from app.routines import helpers as _helpers

            p = params or {}
            fake = {"name": _helpers.clean_name(p.get("name") or ""), "duty": str(p.get("duty") or ""),
                    "schedule": {"every": p.get("every") or "day", "times": p.get("times") or ["09:00"],
                                 "weekday": p.get("weekday") or 0, "day": p.get("day") or 1},
                    "handoff_to": _helpers.clean_name(p.get("handoff_to") or "")}
            verdict["summary"] = "新增" + _helpers.describe(fake) + "（時間到會自己上工，職責裡的事不會再問）"
        if tool_name in ("gmail_organize", "gmail_unsubscribe"):
            q = str((params or {}).get("query") or "").strip()
            box = str((params or {}).get("account") or "").strip()
            box = f"信箱 {box} 的 " if "@" in box else ""
            if tool_name == "gmail_unsubscribe":
                verdict["summary"] = f"在 {box}Gmail 取消訂閱符合「{q}」的寄件者（之後不再收它的信）"
            else:
                what = "移到垃圾桶（30 天內可以救回）" if (params or {}).get("action") == "trash" else "回報為垃圾郵件"
                scope = "全部" if (params or {}).get("every_match", True) else "第一頁的"
                verdict["summary"] = f"把 {box}Gmail 裡符合「{q}」的{scope}信{what}"
        if tool_name == "social_reply_plan":
            from app.social import replies as _replies
            from app.social import schedule as _sched

            platform = str((params or {}).get("platform") or "").lower()
            # The window first, then the account (the one order of reasons, P0d N2).
            tied = _reply_list_window()
            if tied.get("refused"):
                return tied["refused"]
            who = _replies.account_for(platform, params or {})
            if not who.get("name"):
                return {"allow": False, "risk": "high", "requires_confirmation": False,
                        "reason": "account_not_named", "explanation": who.get("message") or ""}
            verdict["summary"] = (f"用帳號「{who['name']}」" + _replies.summary(
                _sched.PLATFORM_WORDS.get(platform, platform), (params or {}).get("replies") or [])
                + str(tied.get("note") or ""))
            verdict["reply_account"] = who["name"]
            try:
                from app.browser import task_binding as _tb

                _replies.note_named(_tb.task_key(), platform, who["name"])
                if tied.get("window"):
                    # The list is approved for THIS window: checked again when the owner
                    # answers (the paused call carries it too, for a 小言 that restarted).
                    verdict["reply_window"] = tied["window"]
                    _replies.note_window(_tb.task_key(), platform, tied["window"])
            except Exception:  # noqa: BLE001 - the resumed call then reads the account again
                pass
        if tool_name == "cutout_engine_install":
            from app.media import ai_cutout

            verdict["summary"] = (f"下載 AI 去背模型 {ai_cutout.MODEL_NAME}（約 {ai_cutout.MODEL_MB} MB，"
                                  f"來源 {ai_cutout.SOURCE}），裝好後人像、商品照的複雜背景也能去背")
        if tool_name == "offline_voice_install":
            from app.voice.tts import sherpa_melo

            verdict["summary"] = (f"下載離線語音模型 {sherpa_melo.MODEL_NAME}（約 {sherpa_melo.MODEL_MB} MB，"
                                  f"來源 {sherpa_melo.SOURCE}），裝好後沒網路也能用自然的聲音回話")
        return verdict
    return {"allow": True, "risk": "low", "requires_confirmation": False, "reason": "low_risk"}


def _finds_nothing(params: dict, target: str) -> bool:
    """Only replacements, and none of the texts to replace is in the Word file."""
    pairs = [p for p in (params.get("replace") or []) if isinstance(p, dict) and p.get("old")]
    if not pairs or params.get("title") or params.get("append") or not str(target).lower().endswith(".docx"):
        return False
    try:
        import docx

        document = docx.Document(str(target))
        text = "\n".join(p.text for p in document.paragraphs)
        text += "\n".join(c.text for t in document.tables for row in t.rows for c in row.cells)
    except Exception:  # noqa: BLE001 - unreadable: ask as usual
        return False
    return not any(str(p["old"]) in text for p in pairs)


def _file_edit_summary(params: dict) -> str:
    """「改「租約.docx」：「36,000」改成「40,000」（改之前先備份，說「復原」可以改回來）」 - the
    question had read out the tool's description (「改標題、把某段文字換成另一段、在最後加段落」)
    and named no change (accuracy benchmark, 2026-11-07)."""
    import ntpath

    name = ntpath.basename(str(params.get("path") or "").rstrip("\\/")) or "這個檔案"
    parts = []
    if params.get("title"):
        parts.append(f"標題改成「{str(params['title'])[:24]}」")
    for pair in (params.get("replace") or [])[:3]:
        if isinstance(pair, dict) and pair.get("old"):
            parts.append(f"「{str(pair['old'])[:20]}」改成「{str(pair.get('new') or '')[:20]}」")
    for para in (params.get("append") or [])[:2]:
        parts.append(f"最後加一段「{str(para)[:20]}」")
    for cell in (params.get("cells") or [])[:4]:
        if isinstance(cell, dict) and cell.get("cell"):
            parts.append(f"{str(cell['cell']).upper()} 改成「{str(cell.get('value') or '')[:20]}」")
    rows = params.get("append_rows") or []
    for row in rows[:2]:
        if isinstance(row, (list, tuple)):
            parts.append("最後加一列「" + "、".join(str(v) for v in row)[:30] + "」")
    if len(rows) > 2:
        parts.append(f"共加 {len(rows)} 列")
    return (f"改「{name}」：" + "；".join(parts or ["修改內容"])
            + "（改之前先備份，說「復原」可以改回來；接下來這份檔案的修改就不再逐一問你）")


def _overwrite_summary(tool_name: str, params: dict) -> str:
    """Say which file goes where and what it replaces. Reliability test, 2026-11-15, run 8:
    the question read 「移動檔案或資料夾到目的地：…_8_1.xlsx」 - the SOURCE named as the
    destination, and nothing about the file of that name that was about to be replaced
    (it was backed up, and 「復原」 brings it back, but the owner was never told)."""
    import ntpath

    src = str(params.get("src") or "").rstrip("\\/")
    dst = str(params.get("dst") or "").rstrip("\\/")
    src_name = ntpath.basename(src) or "這個檔案"
    verb = "複製到" if tool_name == "file_copy" else "移到"
    target = dst
    try:
        d = Path(dst)
        if d.is_dir():
            target = str(d / src_name)
        replaces = Path(target).is_file()
    except (OSError, ValueError):
        replaces = False
    line = f"把「{src_name}」{verb}「{target or '目的地'}」"
    if replaces:
        line += (f"，會取代那裡現有的同名檔案「{ntpath.basename(target)}」"
                 "（被取代的檔案會先備份，說「復原」可以找回）")
    return line


# Documents the owner said yes to changing, and when (see the edit_document rule).
EDIT_APPROVAL_COVERS_S = 30 * 60
_EDITS_APPROVED: dict[str, float] = {}


def _edit_key(tool_name: str, params: dict, target: Any = None) -> str:
    """The document a change is made to: its file, or - an open document never saved -
    its name."""
    params = params or {}
    if target:
        c = canonicalize(str(target))
        return str(c).lower() if c is not None else str(target).lower()
    if tool_name == "office_live_edit":
        name = str(params.get("document") or "").strip().lower()
        return f"live:{name}" if name else ""
    return ""


def _edit_approved_lately(key: str) -> bool:
    return bool(key) and time.monotonic() - _EDITS_APPROVED.get(key, -1e9) < EDIT_APPROVAL_COVERS_S


def note_edit_approved(tool_name: str, params: dict) -> None:
    """The owner said yes to a change of this document: its next changes go ahead."""
    if _TOOL_ACTION.get(tool_name) != "edit_document":
        return
    try:
        target = None
        if tool_name == "office_live_edit":
            from app.desktop import office_live

            target = office_live.full_path(str((params or {}).get("document") or ""),
                                           str((params or {}).get("app") or "")) or None
        else:
            target = next((v for k in _PATH_KEYS for v in [(params or {}).get(k)]
                           if isinstance(v, str) and v), None)
        for key in {_edit_key(tool_name, params, target), _edit_key(tool_name, params, None)}:
            if key:
                _EDITS_APPROVED[key] = time.monotonic()
    except Exception:  # noqa: BLE001 - remembering a yes must never stop the change itself
        pass


def _live_edit_summary(params: dict) -> str:
    """「改開著的「家用帳.xlsx」：A5 寫「合計」、B5 寫公式 =SUM(B2:B4)（改之前先備份，不存檔）」 -
    the generic line was the tool's description and named no file and no change."""
    doc = str(params.get("document") or "").strip() or "開著的檔案"
    parts = []
    cells = params.get("cells") if isinstance(params.get("cells"), dict) else {}
    for ref, value in list(cells.items())[:4]:
        text = str(value)
        parts.append(f"{str(ref).upper()} 寫{'公式 ' + text if text.startswith('=') else '「' + text[:20] + '」'}")
    if len(cells) > 4:
        parts.append(f"等 {len(cells)} 格")
    rows = params.get("append_rows") if isinstance(params.get("append_rows"), list) else []
    if rows:
        parts.append(f"最後加 {len(rows)} 列")
    pairs = [p for p in (params.get("replace") or []) if isinstance(p, dict) and p.get("find")]
    for pair in pairs[:3]:
        parts.append(f"「{str(pair['find'])[:20]}」改成「{str(pair.get('with') or '')[:20]}」")
    if len(pairs) > 3:
        parts.append(f"等 {len(pairs)} 處")
    if params.get("append"):
        parts.append("最後加一段")
    saving = "改完存檔" if params.get("save") else "不存檔"
    return (f"改開著的「{doc}」：" + "、".join(parts or ["修改內容"])
            + f"（改之前先備份，{saving}；接下來這份文件的修改就不再逐一問你）")
