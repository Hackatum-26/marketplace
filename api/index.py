"""Vercel serverless entrypoint.

Vercel imports `app` from this module and serves it as an ASGI function.
Locally the service still runs via `uvicorn app.main:app` — this file exists
only so the deployed bundle has a single, predictable entrypoint.
"""

import sys
from pathlib import Path

# The builder's working directory is not guaranteed to be this one, so make
# the `app` package importable regardless of where it invokes us from.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.main import app  # noqa: E402

__all__ = ["app"]
