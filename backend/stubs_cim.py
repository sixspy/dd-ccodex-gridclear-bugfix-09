"""CIM 电网拓扑桥接空桩（501）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from auth import AuthHeader, require_user

router = APIRouter(prefix="/api/stubs/cim_topology_bridge", tags=["stubs"])


@router.get("/")
def stub_info():
    return {
        "module": "cim_topology_bridge",
        "status": "not_implemented",
        "hint": "CIM 拓扑同步留作后续扩展",
    }


@router.get("/nodes")
def topology_nodes(authorization: AuthHeader):
    require_user(authorization)
    raise HTTPException(501, "CIM 拓扑桥接未实现")


@router.post("/sync")
def sync_topology(authorization: AuthHeader):
    from auth import require_dispatcher

    require_dispatcher(authorization)
    raise HTTPException(501, "CIM 同步任务未实现")