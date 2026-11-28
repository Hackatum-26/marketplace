"""Local API server with auto-reload, serving the same app Vercel runs.

    backend/.venv/Scripts/python dev.py         # in-memory mock data
    backend/.venv/Scripts/python dev.py --db    # local Supabase (`supabase db start`)

For the UI with hot reload, also run `npm run dev` in web/ and open
http://127.0.0.1:5173 — Vite forwards /v1 here. http://127.0.0.1:8000 serves
the last `npm run build`. Set PORT to use another port.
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
        "main:app",
        host="127.0.0.1",
        port=port,
        reload=True,
        reload_dirs=["backend/app", "contract"],
        reload_includes=["*.py", "*.json"],
    )
