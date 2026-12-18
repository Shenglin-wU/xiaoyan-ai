"""Start a privacy-safe evidence session for the current checkpoint."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import quality_session


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", help="Git commit SHA; defaults to HEAD")
    args = parser.parse_args()
    session = quality_session.start(checkpoint_commit=args.checkpoint)
    print(json.dumps(session, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
