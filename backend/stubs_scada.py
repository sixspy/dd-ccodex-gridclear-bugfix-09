"""SCADA 表计桥接空桩（501）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher

router = APIRouter(prefix="/api/stubs/scada_meter_bridge", tags=["stubs"])


class MeterPullIn(BaseModel):
    meter_ids: list[str]


@router.get("/")
def stub_info():
    return {
        "module": "scada_meter_bridge",
        "status": "not_implemented",
        "hint": "现场表计采集尚未接入出清台",
    }


@router.post("/pull")
def pull_meters(body: MeterPullIn, authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "SCADA 表计桥接未实现，无法拉取实时电量")


@router.get("/meters")
def list_meters(authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "SCADA 表计目录未接入")