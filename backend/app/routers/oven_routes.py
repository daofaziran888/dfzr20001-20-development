"""干燥炉位路由：空炉筛选、接料券预约/撤销、发酵出料、占用与干燥历史查询。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.oven import oven_service

router = APIRouter(prefix="/api/oven", tags=["干燥炉位接料"])


class ReservePayload(BaseModel):
    oven_id: int
    fermentation_id: int
    team: str | None = None
    request_id: str = ""
    weight: float | None = None


class DischargePayload(BaseModel):
    fermentation_id: int
    ticket_id: int
    actual_weight: float | None = None
    request_id: str = ""
    values: dict[str, Any] = Field(default_factory=dict)


@router.get("/ovens")
def list_ovens() -> dict[str, Any]:
    """列出全部干燥炉及当前占用概要。"""
    items = []
    for oven in oven_service.list_ovens():
        active = oven_service.active_ticket_of_oven(int(oven["id"]))
        items.append({
            "炉ID": oven["id"],
            "炉号": oven.get("炉号"),
            "炉位名称": oven.get("炉位名称"),
            "适用茶类": oven.get("适用茶类"),
            "最大投入量": oven.get("最大投入量"),
            "可接上游": oven.get("可接上游"),
            "运行状态": oven.get("运行状态"),
            "当前占用": active,
            "是否空炉": active is None,
        })
    return {"ok": True, "total": len(items), "items": items}


@router.get("/search")
def search_ovens(
    fermentation_id: int = Query(..., description="准备进入干燥的发酵记录ID"),
    weight: float | None = Query(default=None, description="覆盖待出料重量（kg）"),
) -> dict[str, Any]:
    """按发酵茶批筛选空炉，逐炉解释可用/已有真实预约/已经上料/当前无资格。"""
    try:
        result = oven_service.search_available_ovens(fermentation_id, weight)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "detail": result}


@router.post("/tickets")
def reserve_ticket(payload: ReservePayload) -> dict[str, Any]:
    """发起炉位接料预约，返回炉位接料券（未出料状态）。"""
    ticket, message = oven_service.reserve_ticket(
        payload.oven_id, payload.fermentation_id,
        team=payload.team, request_id=payload.request_id, weight=payload.weight)
    if ticket is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "ticket": ticket}


@router.get("/tickets")
def list_tickets(
    fermentation_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    """查询接料券（可按发酵记录/状态过滤，作废券同样保留可查）。"""
    items = oven_service.list_tickets(fermentation_id, status)
    return {"ok": True, "total": len(items), "items": items}


@router.post("/tickets/{ticket_id}/revoke")
def revoke_ticket(ticket_id: int) -> dict[str, Any]:
    """撤销尚未出料的预约；已上料的历史占用拒绝撤销，凭证始终保留。"""
    ticket, message = oven_service.revoke_ticket(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "ticket": ticket}


@router.post("/discharge")
def discharge(payload: DischargePayload) -> dict[str, Any]:
    """发酵工作台提交出料：凭未作废且属于本批的接料券占用炉位并生成干燥记录。"""
    drying, message = oven_service.discharge_from_fermentation(
        payload.fermentation_id, payload.ticket_id,
        actual_weight=payload.actual_weight,
        request_id=payload.request_id, values=payload.values)
    if drying is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "drying": drying}


@router.get("/occupations/{oven_id}")
def get_occupation(oven_id: int) -> dict[str, Any]:
    """查询炉位当前占用、凭据历史与实际干燥记录（含原炉位、入炉重量、批号）。"""
    try:
        result = oven_service.get_oven_occupation(oven_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"ok": True, "detail": result}


@router.get("/drying-records")
def get_drying_records(
    batch_no: str | None = Query(default=None),
    oven_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """最终干燥记录反查实际入炉的是哪批，也可按炉位查历史。"""
    items = oven_service.get_drying_records(batch_no, oven_id)
    return {"ok": True, "total": len(items), "items": items}
