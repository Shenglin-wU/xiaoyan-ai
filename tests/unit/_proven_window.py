"""A job window as the isolated launch would have proven it, for unit tests of the session around
it (2026-11-30). Since then a window is the session's only with the launch's proof
(tests/integration/isolated_browser); tests that are about something else - reading the bar,
stopping, cleanup - get their window this way. Nothing real is started or looked at.
"""

from __future__ import annotations

from tests.integration import isolated_browser as iso
from tests.integration import live_session_guard as guard

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def process_for(s, profile: str, *, pid: int = 4242, started_after: float = 1.0, **over) -> dict:
    ident = {"exists": True, "pid": pid, "started": s.started + started_after, "image": CHROME,
             "command_line": f'"{CHROME}" --user-data-dir={profile} --no-first-run --new-window x'}
    ident.update(over)
    return ident


def open_proven(monkeypatch, s, handle: str = "900", *, url: str = "http://127.0.0.1:4004/page/n399",
                profile: str | None = None, ident: dict | None = None) -> dict:
    """Open `handle` as a proven job window. The session's identity stub answers with that
    window's process (and as before for every other window)."""
    profile = profile or str(s.run_dir / "chrome_profile")
    ident = dict(ident or process_for(s, profile))
    stand_ins = getattr(s, "_stand_in_windows", None)
    if stand_ins is None:
        stand_ins = s._stand_in_windows = {}
        previous = guard.Session._identity

        def identity(h):
            return dict(stand_ins[str(h)]) if str(h) in stand_ins else previous(h)

        monkeypatch.setattr(guard.Session, "_identity", staticmethod(identity))
    stand_ins[str(handle)] = ident
    s.opened(handle, url=url, profile_dir=profile,
             proof=iso.proof_of(handle, ident, profile=profile, exe=ident["image"], launched_at=s.started))
    return ident
