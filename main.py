"""Vercel entrypoint: Vercel auto-detects a top-level `app` in a root main.py.

The service lives in backend/ as the `app` package, so put backend/ on the
import path rather than restructuring it. Locally the service still runs from
backend/ with `uvicorn app.main:app`.
"""

import sys
from pathlib import Path

from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from app.main import app  # noqa: E402

_INDEX = ROOT / "public" / "index.html"


# Vercel's CDN serves public/ files at their own paths, but projects report
# `/` falling through to the function instead of resolving to index.html.
# If the CDN does answer `/`, this route is simply never reached.
@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(_INDEX)


__all__ = ["app"]
