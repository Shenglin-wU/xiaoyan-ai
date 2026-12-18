"""Minimal local skill store.

This layer can list, validate, inspect, and install local skill packages. It is
deliberately conservative: downloaded or generated skills are never installed
without owner confirmation, and installed skills remain guidance for the normal
agent loop instead of executable shortcuts around safety.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from app import paths

MANIFEST = "skill.json"
README = "SKILL.md"
MAX_SKILL_ZIP_BYTES = 5 * 1024 * 1024
MAX_SKILL_ZIP_FILES = 200
MAX_SKILL_ZIP_UNCOMPRESSED_BYTES = 12 * 1024 * 1024
MAX_SKILL_ZIP_MEMBER_BYTES = 5 * 1024 * 1024
_ID_RE = re.compile(r"^[a-z][a-z0-9_\-]{2,63}$")

# The marker a shipped skill carries. It has always been written as "xiaoyan" by
# app/skills/bundled.py, but delete_skill guarded on the literal "bundled" — so the
# guard never once matched, a built-in skill could be deleted, and the next
# bundled.sync() reinstalled it: 「已刪除」 followed by the skill reappearing.
BUILTIN_MANAGED_BY = "xiaoyan"


class SkillNotFoundError(ValueError):
    """No installed skill with this (valid) id. A ValueError so existing callers
    that catch ValueError keep working; the API maps it to 404."""


@dataclass(frozen=True)
class Skill:
    skill_id: str
    name: str
    description: str
    version: str
    path: str
    permissions: list[str]
    triggers: list[str]
    allowed_tools: list[str]
    source_url: str = ""
    source_license: str = ""
    managed_by: str = ""
    author: str = ""
    applicability: list[str] | None = None
    success_conditions: list[str] | None = None
    fallback: str = "general_agent"
    risk: str = "low"
    enabled: bool = True

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "permissions": list(self.permissions),
            "triggers": list(self.triggers),
            "allowed_tools": list(self.allowed_tools),
            "source_url": self.source_url,
            "source_license": self.source_license,
            "managed_by": self.managed_by,
            "author": self.author,
            "applicability": list(self.applicability or []),
            "success_conditions": list(self.success_conditions or []),
            "fallback": self.fallback,
            "risk": self.risk,
            "enabled": self.enabled,
        }


def _skills_changed() -> None:
    """A skill is being installed, switched or removed: nothing answers from before it."""
    from app.agent import turn_memo

    turn_memo.forget()


def list_skills() -> list[dict[str, Any]]:
    """Every installed skill. Reading them is ~7 ms a time (folders made, the bundled
    skills checked, every skill.json loaded) and one turn asked 14 times: inside a turn
    the disk is read once (turn_memo; a tool call or a skill change reads it again)."""
    import copy

    from app.agent import turn_memo

    return copy.deepcopy(turn_memo.once("skills", str(paths.SKILLS_PATH), _list_skills))


def _list_skills() -> list[dict[str, Any]]:
    from app.skills import bundled

    paths.ensure_dirs()
    bundled.sync()
    out: list[dict[str, Any]] = []
    for p in sorted(paths.SKILLS_PATH.iterdir()):
        if not p.is_dir():
            continue
        try:
            out.append(load_skill(p).public_dict())
        except Exception as exc:  # noqa: BLE001
            out.append({"id": p.name, "enabled": False, "error": f"{type(exc).__name__}: {exc}"})
    return out


def load_skill(path: Path) -> Skill:
    manifest_path = path / MANIFEST
    md_path = path / README
    if not manifest_path.exists():
        raise ValueError("missing skill.json")
    if not md_path.exists():
        raise ValueError("missing SKILL.md")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    sid = str(data.get("id") or path.name)
    if not _ID_RE.match(sid):
        raise ValueError("invalid skill id")
    permissions = data.get("permissions") or []
    if not isinstance(permissions, list) or not all(isinstance(x, str) for x in permissions):
        raise ValueError("permissions must be a string list")
    triggers = data.get("triggers") or []
    if not isinstance(triggers, list) or not all(isinstance(x, str) for x in triggers):
        raise ValueError("triggers must be a string list")
    allowed_tools = data.get("allowed_tools") or []
    if not isinstance(allowed_tools, list) or not all(isinstance(x, str) for x in allowed_tools):
        raise ValueError("allowed_tools must be a string list")
    applicability = data.get("applicability") or data.get("conditions") or []
    success_conditions = data.get("success_conditions") or []
    if not isinstance(applicability, list) or not all(isinstance(x, str) for x in applicability):
        raise ValueError("applicability must be a string list")
    if not isinstance(success_conditions, list) or not all(isinstance(x, str) for x in success_conditions):
        raise ValueError("success_conditions must be a string list")
    return Skill(
        skill_id=sid,
        name=str(data.get("name") or sid),
        description=str(data.get("description") or ""),
        version=str(data.get("version") or "0.1.0"),
        path=str(path),
        permissions=permissions,
        triggers=triggers,
        allowed_tools=allowed_tools,
        source_url=str(data.get("source_url") or ""),
        source_license=str(data.get("source_license") or ""),
        managed_by=str(data.get("managed_by") or ""),
        author=str(data.get("author") or ""),
        applicability=applicability,
        success_conditions=success_conditions,
        fallback=str(data.get("fallback") or "general_agent"),
        risk=str(data.get("risk") or "low"),
        enabled=bool(data.get("enabled", True)),
    )


def read_skill(skill_id: str) -> dict[str, Any]:
    path = _installed_skill_path(skill_id)
    skill = load_skill(path)
    body = (path / README).read_text(encoding="utf-8")
    return {**skill.public_dict(), "instructions": body}


def inspect_candidate(source_dir: str) -> dict[str, Any]:
    p = Path(source_dir).expanduser().resolve()
    if not p.exists() or not p.is_dir():
        return {"ok": False, "reason": "source_dir_not_found"}
    try:
        skill = load_skill(p)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"invalid_skill:{type(exc).__name__}", "message": str(exc)}
    return {
        "ok": True,
        "skill": skill.public_dict(),
        "requires_owner_confirmation": True,
        "install_preview": f"Install skill '{skill.name}'? Xiaoyan will ask before enabling new permissions.",
    }


def _bundled_ids() -> set[str]:
    from app.skills import bundled

    try:
        return {p.name for p in bundled.BUNDLED_ROOT.iterdir() if p.is_dir()}
    except OSError:
        return set()


def _is_builtin_installed(path: Path) -> bool:
    try:
        return load_skill(path).managed_by == BUILTIN_MANAGED_BY
    except Exception:  # noqa: BLE001
        return False


def install_from_local(source_dir: str, *, owner_confirmed: bool = False,
                       _restoring_history: bool = False) -> dict[str, Any]:
    """Install a skill folder (zip import, marketplace, taught, generated…).

    Only Xiaoyan's own bundle may carry the built-in marker. An imported
    skill.json saying managed_by "xiaoyan" used to install as a built-in and could
    then never be deleted; one reusing a built-in's id installed 「ok」 and was
    silently put back by bundled.sync(). The marker is dropped on import and a
    built-in id is refused. ``_restoring_history`` is rollback's own snapshot,
    which may restore a built-in to its previous revision."""
    _skills_changed()
    preview = inspect_candidate(source_dir)
    if not preview.get("ok"):
        return preview
    if not owner_confirmed:
        return {**preview, "ok": False, "reason": "owner_confirmation_required"}
    src = Path(source_dir).expanduser().resolve()
    skill = load_skill(src)
    dst = _skill_path(skill.skill_id)
    if not _restoring_history and (skill.skill_id in _bundled_ids()
                                   or (dst.exists() and _is_builtin_installed(dst))):
        return {"ok": False, "reason": "builtin_skill_id_taken",
                "skill_id": skill.skill_id,
                "message": f"「{skill.skill_id}」是小言內建技能的名稱，不能用匯入的技能覆蓋；"
                           "請把技能改用別的 id 再安裝。"}
    if dst.exists():
        _snapshot_current(dst)
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    if not _restoring_history and skill.managed_by == BUILTIN_MANAGED_BY:
        manifest_path = dst / MANIFEST
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data.pop("managed_by", None)
        manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
    installed = load_skill(dst)
    return {"ok": True, "installed": installed.public_dict()}


def set_enabled(skill_id: str, enabled: bool) -> dict[str, Any]:
    _skills_changed()
    path = _installed_skill_path(skill_id)
    skill = load_skill(path)
    _snapshot_current(path)
    manifest_path = path / MANIFEST
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["enabled"] = bool(enabled)
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "skill": load_skill(path).public_dict()}


def delete_skill(skill_id: str, *, owner_confirmed: bool = False) -> dict[str, Any]:
    _skills_changed()
    if not owner_confirmed:
        return {"ok": False, "reason": "owner_confirmation_required"}
    path = _installed_skill_path(skill_id)
    skill = load_skill(path)
    if skill.managed_by == BUILTIN_MANAGED_BY:
        return {"ok": False, "reason": "bundled_skill_cannot_be_deleted"}
    _snapshot_current(path)
    shutil.rmtree(path)
    return {"ok": True, "deleted": skill_id}


def version_history(skill_id: str) -> list[dict[str, Any]]:
    """Saved revisions, newest first. A deleted skill keeps its history (so it can
    be restored); an id that was never installed is SkillNotFoundError, and
    reading never creates a folder."""
    root = _history_root(skill_id, create=False)
    if not root.exists():
        if not (_skill_path(skill_id) / MANIFEST).exists():
            raise SkillNotFoundError("skill not found")
        return []
    result = []
    for path in sorted(root.iterdir(), reverse=True):
        if not path.is_dir():
            continue
        try:
            item = load_skill(path).public_dict()
            result.append({"revision": path.name, "skill": item})
        except Exception:  # noqa: BLE001 - ignore incomplete historic snapshots
            continue
    return result


def rollback(skill_id: str, revision: str, *, owner_confirmed: bool = False) -> dict[str, Any]:
    _skills_changed()
    if not owner_confirmed:
        return {"ok": False, "reason": "owner_confirmation_required"}
    if not re.match(r"^[0-9A-Za-z_-]+$", revision or ""):
        return {"ok": False, "reason": "invalid_revision"}
    source = _history_root(skill_id, create=False) / revision
    if not source.is_dir():
        return {"ok": False, "reason": "revision_not_found"}
    return install_from_local(str(source), owner_confirmed=True, _restoring_history=True)


def _history_root(skill_id: str, *, create: bool = True) -> Path:
    if not _ID_RE.match(skill_id or ""):
        raise ValueError("invalid skill id")
    root = paths.DATA_ROOT / "skill_history" / skill_id
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _snapshot_current(path: Path) -> str:
    if not path.is_dir() or not (path / MANIFEST).exists():
        return ""
    revision = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    target = _history_root(path.name) / revision
    shutil.copytree(path, target)
    return revision


def install_from_zip_bytes(data: bytes, *, owner_confirmed: bool = False,
                           source_name: str = "") -> dict[str, Any]:
    """Install a downloaded skill zip through the same local confirmation gate.

    The website marketplace downloads a normal zip containing one skill folder
    with ``skill.json`` and ``SKILL.md``.  This importer rejects path traversal,
    absolute paths, empty archives, and archives without exactly one installable
    skill root.  It extracts only into the draft area, then calls
    ``install_from_local`` so validation and overwrite behavior stay identical.
    """
    _skills_changed()
    if not data:
        return {"ok": False, "reason": "empty_zip"}
    if len(data) > MAX_SKILL_ZIP_BYTES:
        return {"ok": False, "reason": "zip_too_large"}
    try:
        zf = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile:
        return {"ok": False, "reason": "invalid_zip"}

    roots: set[str] = set()
    files: list[zipfile.ZipInfo] = []
    total_uncompressed = 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        if len(files) >= MAX_SKILL_ZIP_FILES:
            return {"ok": False, "reason": "zip_too_many_files"}
        if info.file_size > MAX_SKILL_ZIP_MEMBER_BYTES:
            return {"ok": False, "reason": "zip_member_too_large"}
        total_uncompressed += int(info.file_size or 0)
        if total_uncompressed > MAX_SKILL_ZIP_UNCOMPRESSED_BYTES:
            return {"ok": False, "reason": "zip_uncompressed_too_large"}
        parts = Path(info.filename).parts
        if not parts or _unsafe_zip_parts(parts):
            return {"ok": False, "reason": "unsafe_zip_path"}
        files.append(info)
        roots.add(parts[0])
    if not files:
        return {"ok": False, "reason": "empty_zip"}
    if len(roots) != 1:
        return {"ok": False, "reason": "multiple_skill_roots"}

    root = next(iter(roots))
    names = {Path(info.filename).as_posix() for info in files}
    if f"{root}/{MANIFEST}" not in names or f"{root}/{README}" not in names:
        return {"ok": False, "reason": "missing_skill_files"}

    draft_root = paths.SKILL_DRAFTS_PATH / _draft_name_from_zip(source_name or root)
    if draft_root.exists():
        shutil.rmtree(draft_root)
    draft_root.mkdir(parents=True, exist_ok=True)
    try:
        for info in files:
            rel = Path(*Path(info.filename).parts[1:])
            if not rel.parts or _unsafe_zip_parts(rel.parts):
                return {"ok": False, "reason": "unsafe_zip_path"}
            target = (draft_root / rel).resolve()
            if not _is_relative_to(target, draft_root.resolve()):
                return {"ok": False, "reason": "unsafe_zip_path"}
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        return install_from_local(str(draft_root), owner_confirmed=owner_confirmed)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"zip_extract_failed:{type(exc).__name__}"}


def _unsafe_zip_parts(parts: tuple[str, ...]) -> bool:
    if any(part in ("", ".", "..") for part in parts):
        return True
    joined = str(Path(*parts))
    return Path(joined).is_absolute() or re.match(r"^[A-Za-z]:", joined) is not None


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _draft_name_from_zip(name: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "market_skill").lower()).strip("_-")
    if not stem:
        stem = "market_skill"
    return ("zip_" + stem)[:80]


def _skill_path(skill_id: str) -> Path:
    if not _ID_RE.match(skill_id or ""):
        raise ValueError("invalid skill id")
    paths.ensure_dirs()
    return paths.SKILLS_PATH / skill_id


def _installed_skill_path(skill_id: str) -> Path:
    """The folder of an INSTALLED skill; SkillNotFoundError when there is none."""
    path = _skill_path(skill_id)
    if not (path / MANIFEST).is_file():
        raise SkillNotFoundError("skill not found")
    return path


def export_skill_zip(skill_id: str) -> tuple[str, bytes]:
    """Zip an installed skill's folder (skill.json + SKILL.md + any bundled files) into
    shareable bytes — the local half of 「技能可以分享給別人」. Returns (filename, zip_bytes).
    The id is validated (no path traversal); only files UNDER the skill folder are included."""
    import io
    import zipfile

    path = _skill_path(skill_id)
    if not (path / MANIFEST).exists() or not (path / README).exists():
        raise ValueError("skill not found")
    root = path.resolve()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(path.rglob("*")):
            if not f.is_file():
                continue
            rf = f.resolve()
            try:                              # never follow a symlink out of the skill folder
                rf.relative_to(root)
            except ValueError:
                continue
            zf.write(f, arcname=str(Path(skill_id) / f.relative_to(path)))
    return f"{skill_id}.zip", buf.getvalue()
