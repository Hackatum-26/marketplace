"""Vercel entrypoint: Vercel auto-detects a top-level `app` in a root main.py.

The service lives in backend/ as the `app` package, so put backend/ on the
import path rather than restructuring it. Locally the service still runs from
backend/ with `uvicorn app.main:app`.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from app.main import app  # noqa: E402

# The React app's build (web/dist, from `npm run build`). On Vercel these
# files are promoted to the CDN at build time; API routes always take
# priority, and client-side routes like /charity fall back to index.html.
# check_dir=False so the API still imports (tests, CI) before a web build.
app.frontend("/", directory="web/dist", fallback="index.html", check_dir=False)

__all__ = ["app"]
