"""Opens 小言 AI. Started by the shortcut with the bundled, signed pythonw.exe:

    python311\\pythonw.exe -E -s XiaoyanLauncher.pyw --packaged

Everything it does is in app/bootstrap (standard library only).
"""
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
os.chdir(_ROOT)

from app.bootstrap.launcher import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
