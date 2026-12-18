"""Sync the website release manifest from the built desktop release artifacts.

The public website can read ``release_manifest.json`` so stale Render
environment variables do not keep serving an old installer version.  This
script writes only public update metadata: version, download URL, SHA256, notes.
It never reads or writes secrets.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WEB_ROOT = ROOT.parent / "xiaoyan-web"
INSTALLER_NAME = "XiaoyanAI-Setup.exe"


ASSET_REPO_SLUG = "Shenglin-wU/xiaoyan-releases"
DEFAULT_ASSET_REPO = ROOT.parent / "xiaoyan-releases"


def asset_download_url(version: str, *, asset_repo: Path | None = None) -> str:
    """The URL that actually serves the file, pinned to the commit holding it.

    prepare_public_release.py emits a github.com/.../releases/download/vX URL, and no
    such GitHub release is ever created - the 0.1.25 one 404s to this day. It shipped
    only because the manifest was hand-corrected to a raw URL that release. Deriving
    it here means the next release does not depend on someone remembering.
    """
    import subprocess

    asset_repo = asset_repo or DEFAULT_ASSET_REPO
    if not version or not asset_repo.exists():
        return ""
    try:
        commit = subprocess.run(
            ["git", "-C", str(asset_repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    if not commit:
        return ""
    return (f"https://raw.githubusercontent.com/{ASSET_REPO_SLUG}/{commit}"
            f"/downloads/{version}/{INSTALLER_NAME}")


def url_is_live(url: str, *, timeout: float = 20.0) -> tuple[bool, str]:
    """A published link that 404s is worse than no update at all."""
    import urllib.error
    import urllib.request

    if not url:
        return False, "empty_url"
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (200 <= resp.status < 300), f"http_{resp.status}"
    except urllib.error.HTTPError as e:
        return False, f"http_{e.code}"
    except Exception as e:  # noqa: BLE001 - any network failure means "do not publish"
        return False, f"unreachable:{type(e).__name__}"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


# The note is rendered inside the desktop update window, and every build already
# shipped draws that window at a fixed height. A 77-character note wrapped the
# message past it and the 「立即更新」 button was laid out with 1px of height and
# never mapped -- so 檢查更新 found the new version, showed a window, and gave the
# user nothing to press. The window is content-sized from 0.1.32 onward; this cap
# is for every copy already installed, which will never get that fix any other way.
MAX_NOTE_CHARS = 34


def _default_update_notes(version: str, *, channel: str, render_env: dict[str, Any]) -> str:
    if channel == "stable":
        return str(render_env.get("UPDATE_NOTES") or f"小言 AI Windows {version} 穩定版更新。").strip()
    return f"小言 AI Windows {version} 測試版更新。"


def build_manifest(root: Path = ROOT, *, notes: str = "", channel: str = "beta") -> dict[str, str]:
    installer = _read_json(root / "dist" / "installer-report.json")
    packet = _read_json(root / "reports" / "public-release-packet.json")
    release = packet.get("release") if isinstance(packet.get("release"), dict) else {}
    render_env = packet.get("render_env") if isinstance(packet.get("render_env"), dict) else {}
    version = str(installer.get("version") or release.get("version") or render_env.get("LATEST_APP_VERSION") or "").strip()
    # The asset repo is the source of truth for where the file is; the packet's
    # releases/download URL points at a GitHub release nobody creates.
    download_url = asset_download_url(version, asset_repo=root.parent / "xiaoyan-releases") or str(
        release.get("download_url") or render_env.get("WIN_DOWNLOAD_URL") or "").strip()
    sha256 = str(installer.get("sha256") or release.get("sha256") or render_env.get("WIN_DOWNLOAD_SHA256") or "").strip().lower()
    normalized_channel = channel if channel in {"beta", "stable"} else "beta"
    update_notes = str(notes or _default_update_notes(version, channel=normalized_channel, render_env=render_env)).strip()
    if len(update_notes) > MAX_NOTE_CHARS:
        update_notes = update_notes[:MAX_NOTE_CHARS - 1].rstrip("，。、 ") + "…"
    return {
        "version": version,
        "download_url": download_url,
        "sha256": sha256,
        "notes": update_notes,
    }


def validate_manifest(manifest: dict[str, str]) -> list[str]:
    errors: list[str] = []
    if not manifest.get("version"):
        errors.append("missing_version")
    if not manifest.get("download_url", "").startswith("https://"):
        errors.append("download_url_must_be_https")
    if len(manifest.get("sha256", "")) != 64:
        errors.append("sha256_must_be_64_hex_chars")
    else:
        try:
            int(manifest["sha256"], 16)
        except ValueError:
            errors.append("sha256_must_be_hex")
    return errors


def publish_errors(manifest: dict[str, str]) -> list[str]:
    """Structural errors PLUS a link that actually answers.

    Kept apart from validate_manifest so the structural rules stay pure and offline;
    this is what runs before writing a manifest the website will serve. A published
    update that 404s is worse than no update - the 0.1.25 link still does.
    """
    errors = validate_manifest(manifest)
    url = manifest.get("download_url", "")
    if url.startswith("https://"):
        live, why = url_is_live(url)
        if not live:
            errors.append(f"download_url_not_downloadable:{why}")
    return errors


def write_manifest(web_root: Path, manifest: dict[str, str]) -> Path:
    output = web_root / "release_manifest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-root", default=str(DEFAULT_WEB_ROOT))
    parser.add_argument("--notes", default="")
    parser.add_argument("--channel", choices=["beta", "stable"], default="beta")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    web_root = Path(args.web_root)
    manifest = build_manifest(ROOT, notes=args.notes, channel=args.channel)
    errors = publish_errors(manifest)
    result: dict[str, Any] = {
        "ok": not errors,
        "manifest": manifest,
        "web_root": str(web_root),
        "output": str(web_root / "release_manifest.json"),
        "errors": errors,
        "privacy": "public_release_metadata_only_no_tokens_no_passwords",
    }
    if errors:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    if not args.dry_run:
        write_manifest(web_root, manifest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
