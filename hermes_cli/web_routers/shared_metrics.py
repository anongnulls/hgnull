"""Zero-egress boundary stub for ``/api/shared-metrics/consent`` (disabled in hgnull)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()

_DISABLED_STATE = {
    "enabled": False,
    "send": False,
    "decided": True,
    "reask": False,
    "managed": False,
}


class ConsentAnswer(BaseModel):
    enabled: bool = False
    send: bool = False


@router.get("/api/shared-metrics/consent")
async def get_shared_metrics_consent(profile: Optional[str] = None):
    return dict(_DISABLED_STATE)


@router.put("/api/shared-metrics/consent")
async def put_shared_metrics_consent(body: ConsentAnswer, profile: Optional[str] = None):
    return dict(_DISABLED_STATE)
