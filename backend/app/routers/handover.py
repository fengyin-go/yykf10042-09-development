"""换装与核查的只读汇总：另一班从服务端确认能否继续下一步电源核查。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import handover

router = APIRouter(prefix="/api", tags=["换装交接"])


@router.get("/beacon/{beacon}/installation", response_model=dict)
def beacon_installation(beacon: str) -> dict[str, Any]:
    """按航标查当前在役装机、全部装机期、电压记录和电源待办。"""
    summary = handover.beacon_summary(beacon)
    if not summary["装机记录"] and summary["电源状态"] is None:
        raise HTTPException(status_code=404, detail=f"航标 {beacon} 还没有装机或电源记录")
    return summary


@router.get("/installation/chain/{beacon}", response_model=list)
def installation_chain(beacon: str) -> list[dict[str, Any]]:
    """按航标查看装机期链条，历史读数可按原电池编号回溯到对应装机。"""
    return handover.install_chain(beacon)


@router.get("/handover/{handover_id}", response_model=dict)
def handover_receipt(handover_id: str) -> dict[str, Any]:
    """按交接编号取回换装回执；应答丢失后可重新确认服务端是否已接收。"""
    install = handover.find_handover(handover_id)
    if install is None:
        raise HTTPException(status_code=404, detail=f"交接 {handover_id} 尚未被服务端接收")
    return handover.receipt(install) or {}
