"""Build the Windows installer (XiaoyanAI-Setup.exe) from the VERIFIED-CLEAN release.

Pipeline (all light I/O — bundles only the app source, never Chromium/model/venv):
  1. build_release.build()  -> dist/newxiaoyan-clean.zip  (no keys/accounts/tokens)
  2. verify_release.verify() -> abort if any forbidden artifact slipped in
  3. extract the zip into scripts/staging/ (strip the leading 'newxiaoyan/' dir)
  4. stage a minimal CPython runtime (tkinter-capable, no site-packages)
  5. run Inno Setup (ISCC.exe) on scripts/installer.iss -> dist/XiaoyanAI-Setup.exe

Run:  .venv\Scripts\python scripts\build_installer.py
"""
from __future__ import annotations

import shutil
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
STAGING = SCRIPTS / "staging"
DIST = ROOT / "dist"
ISS = SCRIPTS / "installer.iss"
CLEAN_ZIP = DIST / "newxiaoyan-clean.zip"
PY_RUNTIME_DIRS = {"DLLs", "Lib", "tcl"}
PY_RUNTIME_SKIP_DIRS = {
    "__pycache__",
    "site-packages",
    "test",
    "tests",
    "idlelib",
}
PY_RUNTIME_FILES = {
    "concrt140.dll",
    "LICENSE.txt",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "python.exe",
    "python3.dll",
    "python311.dll",
    "pythonw.exe",
    "vcamp140.dll",
    "vccorlib140.dll",
    "vcomp140.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "vcruntime140_threads.dll",
}

_ISCC_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]
_SIGNTOOL_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Windows Kits\10\bin\x64\signtool.exe"),
    Path(r"C:\Program Files (x86)\Windows Kits\10\bin\10.0.22621.0\x64\signtool.exe"),
]


def _find_iscc() -> Path | None:
    for p in _ISCC_CANDIDATES:
        if p.exists():
            return p
    found = shutil.which("ISCC")
    return Path(found) if found else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_signtool() -> Path | None:
    configured = os.environ.get("SIGNTOOL_EXE", "").strip()
    if configured and Path(configured).exists():
        return Path(configured)
    for p in _SIGNTOOL_CANDIDATES:
        if p.exists():
            return p
    found = shutil.which("signtool")
    return Path(found) if found else None


_TIMESTAMP_URL = "http://timestamp.digicert.com"

# Signing is done by Windows' own PowerShell when signtool (Windows SDK) is absent, so a
# release machine needs nothing installed beyond the certificate itself. A cloud
# certificate (Certum SimplySign, SSL.com eSigner CKA) shows up in the Windows
# certificate store, which is where the thumbprint is looked up. Secrets reach the child
# process through its environment, never its command line.
_PS_SIGN = r"""
$ErrorActionPreference = 'Stop'
$thumb = $env:XY_SIGN_THUMB
if ($thumb) {
  $cert = Get-ChildItem -Path ('Cert:\CurrentUser\My\' + $thumb) -ErrorAction SilentlyContinue
  if (-not $cert) { $cert = Get-ChildItem -Path ('Cert:\LocalMachine\My\' + $thumb) -ErrorAction SilentlyContinue }
} else {
  $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(
    $env:XY_SIGN_PFX, $env:XY_SIGN_PFX_PASSWORD)
}
if (-not $cert) { Write-Output '{"error":"certificate_not_found"}'; exit 3 }
$r = Set-AuthenticodeSignature -FilePath $env:XY_SIGN_FILE -Certificate $cert `
       -HashAlgorithm SHA256 -TimestampServer $env:XY_SIGN_TSA
Write-Output (@{status = [string]$r.Status; message = [string]$r.StatusMessage} | ConvertTo-Json -Compress)
"""

_PS_VERIFY = r"""
$s = Get-AuthenticodeSignature -FilePath $env:XY_SIGN_FILE
Write-Output (@{
  status = [string]$s.Status
  signer = [string]$s.SignerCertificate.Thumbprint
  subject = [string]$s.SignerCertificate.Subject
  timestamped = [bool]$s.TimeStamperCertificate
} | ConvertTo-Json -Compress)
"""


def _powershell(script: str, env_extra: dict) -> tuple[int, dict, str]:
    env = dict(os.environ, **env_extra)
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          cwd=str(ROOT), capture_output=True, text=True, env=env,
                          encoding="utf-8", errors="replace", timeout=180)
    out = (proc.stdout or "").strip().splitlines()
    try:
        data = json.loads(out[-1]) if out else {}
    except ValueError:
        data = {}
    return proc.returncode, data, ((proc.stdout or "")[-300:] + (proc.stderr or "")[-300:])


def verify_signature(exe: Path) -> dict:
    """What Windows itself reads from the file: status, signer, timestamp."""
    _rc, data, _tail = _powershell(_PS_VERIFY, {"XY_SIGN_FILE": str(exe)})
    return data


def _sign_installer(exe: Path) -> dict:
    """Authenticode-sign the installer when a signing identity is configured.

    Required: WINDOWS_CODESIGN_THUMBPRINT (a certificate in the Windows store, which is
    where a cloud certificate appears) or WINDOWS_CODESIGN_PFX.
    Optional: WINDOWS_CODESIGN_PFX_PASSWORD, WINDOWS_CODESIGN_TIMESTAMP, SIGNTOOL_EXE.
    Whatever signs it, the result is read back from the file: a run that reports success
    but leaves no signature with the configured signer is not called signed.
    """
    thumb = os.environ.get("WINDOWS_CODESIGN_THUMBPRINT", "").strip().replace(" ", "").upper()
    pfx = os.environ.get("WINDOWS_CODESIGN_PFX", "").strip()
    pwd = os.environ.get("WINDOWS_CODESIGN_PFX_PASSWORD", "")
    tsa = os.environ.get("WINDOWS_CODESIGN_TIMESTAMP", "").strip() or _TIMESTAMP_URL
    if not thumb and not pfx:
        return {"signed": False, "reason": "codesign_identity_not_configured"}
    signtool = _find_signtool()
    if signtool:
        args = [str(signtool), "sign", "/fd", "SHA256", "/tr", tsa, "/td", "SHA256"]
        if thumb:
            args += ["/sha1", thumb]
        else:
            args += ["/f", pfx]
            if pwd:
                args += ["/p", pwd]
        args.append(str(exe))
        proc = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        tool, rc = "signtool", proc.returncode
        tail = (proc.stdout or "")[-500:] + (proc.stderr or "")[-500:]
    else:
        rc, _data, tail = _powershell(_PS_SIGN, {
            "XY_SIGN_FILE": str(exe), "XY_SIGN_THUMB": thumb, "XY_SIGN_PFX": pfx,
            "XY_SIGN_PFX_PASSWORD": pwd, "XY_SIGN_TSA": tsa})
        tool = "powershell"
    found = verify_signature(exe)
    signer = str(found.get("signer") or "").upper()
    expected = thumb or signer
    signed = bool(signer) and signer == expected
    return {"signed": signed, "tool": tool, "returncode": rc,
            "status": found.get("status"), "signer": signer,
            "subject": found.get("subject"), "timestamped": bool(found.get("timestamped")),
            # Valid only once the certificate chains to a root Windows trusts.
            "trusted": found.get("status") == "Valid",
            "tail": tail}


def _extract_stripped(zip_path: Path, dest: Path) -> int:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            if name.endswith("/"):
                continue
            parts = name.split("/", 1)                 # drop leading 'newxiaoyan/'
            rel = parts[1] if len(parts) == 2 else parts[0]
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(name))
            n += 1
    return n


def _python_runtime_source() -> Path:
    configured = os.environ.get("XIAOYAN_PYTHON_RUNTIME", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured))
    candidates.append(Path(sys.base_prefix))
    candidates.append(Path(sys.executable).resolve().parent)
    candidates.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python311")
    for p in candidates:
        if (p / "python.exe").exists() and (p / "pythonw.exe").exists() and (p / "tcl").exists():
            return p
    raise RuntimeError("No tkinter-capable Python 3.11 runtime found. Set XIAOYAN_PYTHON_RUNTIME.")


def _copy_python_runtime(src: Path, dest: Path) -> int:
    """Copy a minimal redistributable CPython runtime into the installer staging.

    Keep the runtime clean: standard library + DLLs + Tcl/Tk + ensurepip only.
    Never copy site-packages, user caches, venvs, docs, or scripts from the build
    machine.
    """
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    copied = 0
    for name in PY_RUNTIME_FILES:
        s = src / name
        if s.exists():
            shutil.copy2(s, dest / name)
            copied += 1
    for dirname in PY_RUNTIME_DIRS:
        sdir = src / dirname
        if not sdir.exists():
            continue
        for path in sdir.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(src)
            rel_parts = {part.lower() for part in rel.parts}
            if rel_parts & PY_RUNTIME_SKIP_DIRS:
                continue
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, out)
            copied += 1
    probe = subprocess.run([str(dest / "python.exe"), "-X", "utf8", "-c",
                            "import tkinter, ensurepip; print('runtime-ok')"],
                           cwd=str(dest.parent), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    if probe.returncode != 0:
        raise RuntimeError("Staged Python runtime failed: " + (probe.stderr or probe.stdout)[-500:])
    return copied


def _probe_staged_runtime_user_path(runtime_dir: Path) -> dict:
    """Prove the bundled runtime can create a venv under a real user-path shape."""
    with tempfile.TemporaryDirectory(prefix="xiaoyan-installer-runtime-") as temp:
        user_root = Path(temp) / "中文 使用者 路徑"
        copied_runtime = user_root / "python311"
        venv_dir = user_root / ".venv"
        shutil.copytree(runtime_dir, copied_runtime)
        base_python = copied_runtime / "python.exe"
        create = subprocess.run(
            [str(base_python), "-X", "utf8", "-m", "venv", str(venv_dir)],
            cwd=str(user_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        venv_python = venv_dir / "Scripts" / "python.exe"
        probe = None
        if create.returncode == 0 and venv_python.is_file():
            probe = subprocess.run(
                [str(venv_python), "-X", "utf8", "-c",
                 "import pip, tkinter, sys; print(sys.executable)"],
                cwd=str(user_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        ok = bool(probe is not None and probe.returncode == 0)
        return {
            "ok": ok,
            "unicode_space_path": " " in str(user_root)
            and any(ord(char) > 127 for char in str(user_root)),
            "venv_created": venv_python.is_file(),
            "runtime_imports_ok": ok,
            "create_returncode": create.returncode,
            "create_error_tail": (create.stderr or create.stdout)[-800:],
            "probe_returncode": probe.returncode if probe is not None else None,
            "probe_error_tail": ((probe.stderr or probe.stdout)[-800:]
                                 if probe is not None and probe.returncode else ""),
        }


def build() -> dict:
    sys.path.insert(0, str(SCRIPTS))
    sys.path.insert(0, str(ROOT))   # release_identity_gate imports `app` directly
    import build_release
    import release_identity_gate
    import verify_release

    identity = release_identity_gate.verify(ROOT)
    if not identity.get("ok"):
        return {"ok": False, "step": "release_identity", "report": identity}

    build_release.build()
    rep = verify_release.verify(CLEAN_ZIP)
    if not rep.get("ok"):
        return {"ok": False, "step": "verify_clean", "report": rep}

    count = _extract_stripped(CLEAN_ZIP, STAGING)
    python_files = _copy_python_runtime(_python_runtime_source(), STAGING / "python311")
    runtime_user_path_probe = _probe_staged_runtime_user_path(STAGING / "python311")
    if not runtime_user_path_probe.get("ok"):
        return {"ok": False, "step": "python_runtime_user_path_probe",
                "report": runtime_user_path_probe}
    if not (STAGING / "XiaoyanLauncher.pyw").exists():
        return {"ok": False, "step": "staging", "error": "launcher missing in staging"}

    iscc = _find_iscc()
    if iscc is None:
        return {"ok": False, "step": "iscc", "error": "Inno Setup (ISCC.exe) not found"}

    # 公開產品版本(RELEASE_VERSION)注入安裝檔,與內部 __version__ 分開。
    try:
        from app import RELEASE_VERSION as _ver
    except Exception:  # noqa: BLE001
        _ver = "0.0.1"
    # The startup window plays the real ball's rest loop; the very first start (before the
    # ball has run and drawn its own) uses this one, in the design blue.
    picture = subprocess.run([sys.executable, "-m", "app.orb.launcher_picture", "--default-tint",
                              "--scale", "1.5", "--out", str(STAGING / "app" / "bootstrap" / "orb_default.bin")],
                             cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if picture.returncode != 0:
        return {"ok": False, "step": "orb_picture", "error": (picture.stderr or picture.stdout)[-600:]}

    iscc_args = [str(iscc), f"/DMyAppVersion={_ver}"]
    if _signing_configured():
        # ISCC signs the uninstaller it embeds (and the setup) through this command; $f is
        # the file, $q a quote. The setup is signed and read back again below either way.
        iscc_args += ["/DUseSignTool",
                      f"/Sxiaoyansign=$q{sys.executable}$q $q{Path(__file__).resolve()}$q --sign-one $f"]
    proc = subprocess.run([*iscc_args, str(ISS)], cwd=str(SCRIPTS),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    exe = DIST / "XiaoyanAI-Setup.exe"
    ok = proc.returncode == 0 and exe.exists()
    signing = _sign_installer(exe) if exe.exists() else {"signed": False, "reason": "installer_missing"}
    sha = _sha256(exe) if exe.exists() else ""
    rep = {"ok": ok, "version": _ver, "staged_files": count,
           "git_commit": identity["git_commit"],
           "quality_session_id": identity["quality_session_id"],
           "staged_python_files": python_files,
           "runtime_user_path_probe": runtime_user_path_probe,
           "installer": str(exe) if exe.exists() else None,
           "sha256": sha,
           "signing": signing,
           "size_mb": round(exe.stat().st_size / 1_048_576, 1) if exe.exists() else 0,
           "iscc_rc": proc.returncode,
           "iscc_tail": (proc.stdout or "")[-600:] + (proc.stderr or "")[-600:]}
    if exe.exists():
        (DIST / "XiaoyanAI-Setup.sha256").write_text(f"{sha}  {exe.name}\n", encoding="utf-8")
        (DIST / "installer-report.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    return rep


def _signing_configured() -> bool:
    return bool(os.environ.get("WINDOWS_CODESIGN_THUMBPRINT", "").strip()
                or os.environ.get("WINDOWS_CODESIGN_PFX", "").strip())


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--sign-one":
    # Called by ISCC (SignTool=xiaoyansign) for each file it signs, the uninstaller included.
    result = _sign_installer(Path(sys.argv[2]))
    sys.exit(0 if result.get("signed") else 1)

if __name__ == "__main__":
    rep = build()
    # A Traditional-Chinese console (cp950) cannot print every character in the
    # report; the 0.1.85 build finished and signed, then failed here on 「ñ」.
    sys.stdout.reconfigure(errors="replace")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
