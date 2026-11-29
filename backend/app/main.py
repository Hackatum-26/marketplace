from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import (
    changes,
    intake,
    matches,
    offers,
    regions,
    requirements,
    route,
    session,
    taxonomy,
)

settings = get_settings()

app = FastAPI(
    title="Doel Exchange API",
    version="1.0.0",
    description="Marketplace side of Doel. Contract frozen at 16:30.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(regions.router, prefix="/v1", tags=["regions"])
app.include_router(taxonomy.router, prefix="/v1", tags=["taxonomy"])
app.include_router(requirements.router, prefix="/v1", tags=["requirements"])
app.include_router(matches.router, prefix="/v1", tags=["matches"])
app.include_router(changes.router, prefix="/v1", tags=["changes"])
app.include_router(offers.router, prefix="/v1", tags=["web: offers"])
app.include_router(session.router, prefix="/v1", tags=["web: session"])
app.include_router(intake.router, prefix="/v1", tags=["web: intake"])
app.include_router(route.router, prefix="/v1", tags=["web: route"])


@app.get("/v1/health")
def health() -> dict:
    return {
        "status": "ok",
        "mock_mode": settings.mock_mode,
        "data_backend": settings.data_backend,
    }
