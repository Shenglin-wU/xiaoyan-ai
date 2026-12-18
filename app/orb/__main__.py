"""Entry point: `python -m app.orb` launches the desktop 對話球."""
from __future__ import annotations

import os

from app.orb.app import main


def _run() -> None:
    """Exit the Windows GUI process even if a native dependency leaves threads alive.

    Tk has already completed the orb's graceful shutdown before ``main`` returns.
    Some audio/native libraries can nevertheless keep non-daemon worker threads
    alive during interpreter finalization. That leaves a headless old orb polling
    the API and competing with the newly launched orb after an update.
    """
    code = 0
    try:
        main()
    except BaseException:
        code = 1
        raise
    finally:
        if os.name == "nt":
            os._exit(code)  # noqa: SLF001 - process boundary, after graceful UI cleanup


if __name__ == "__main__":
    _run()
