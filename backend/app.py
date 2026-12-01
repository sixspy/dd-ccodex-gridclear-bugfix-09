"""电力现货出清台 — FastAPI 入口。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from audit_svc import router as audit_router
from auth import router as auth_router
from clearing_svc import router as clearing_router
from congestion_svc import router as congestion_router
from db import FRONTEND, PRODUCT_META, dashboard_stats, init_db
from gates_svc import router as gates_router
from imbalance_svc import router as imbalance_router
from locks_svc import router as locks_router
from market_svc import router as market_router
from models import PRODUCT, SKELETON
from settlements_svc import router as settlements_router
from snapshots_svc import router as snapshots_router
from stubs_cim import router as cim_stub_router
from stubs_scada import router as scada_stub_router

app = FastAPI(title=PRODUCT, description=SKELETON)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (
    auth_router,
    market_router,
    gates_router,
    clearing_router,
    snapshots_router,
    settlements_router,
    congestion_router,
    imbalance_router,
    locks_router,
    audit_router,
    scada_stub_router,
    cim_stub_router,
):
    app.include_router(r)


@app.on_event("startup")
def _startup() -> None:
    init_db()


@app.get("/api/health")
def health():
    from db import DB_PATH, connect

    with connect() as conn:
        stats = dashboard_stats(conn)
    return {
        "ok": True,
        "product": PRODUCT,
        "skeleton": SKELETON,
        "db": str(DB_PATH),
        "meta": PRODUCT_META,
        **stats,
    }


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")