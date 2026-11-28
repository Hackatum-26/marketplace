"""Local dev server: the API plus the public/ page, reloading on every change.

On Vercel the CDN serves public/; locally nothing does, so this mounts it after
the API routes. Production never imports this file.

    backend/.venv/Scripts/python dev.py         # in-memory mock data
    backend/.venv/Scripts/python dev.py --db    # local Supabase (`supabase db start`)

Then open http://127.0.0.1:8000 (set PORT to use another port).
"""

import os
import sys

LOCAL_DB = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"

if __name__ == "__main__":
    import uvicorn

    if "--db" in sys.argv:
        # Environment, not arguments: the reloader re-imports this module in a
        # fresh process, which inherits the environment but not sys.argv.
        os.environ.setdefault("DATA_BACKEND", "supabase")
        os.environ.setdefault("SUPABASE_DB_URL", LOCAL_DB)
    port = int(os.environ.get("PORT", "8000"))
    print(f"data backend: {os.environ.get('DATA_BACKEND', 'mock')} -> http://127.0.0.1:{port}")
    uvicorn.run(
        "dev:app",
        host="127.0.0.1",
        port=port,
        reload=True,
        reload_dirs=["backend/app", "contract"],
        reload_includes=["*.py", "*.json"],
    )
else:
    from fastapi.staticfiles import StaticFiles

    from main import ROOT, app

    app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="public")
