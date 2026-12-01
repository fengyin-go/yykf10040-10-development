"""当班代签接口：授权换手、代签发起/送出/签收、核对、收尾、补录与班组交班页。

路由层不写业务判断，全部规则在 app.services.proxy.ProxyService；
业务失败统一回 ok=False + 可读 message，与资源动作接口风格保持一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.schemas import (
    GrantPayload,
    HandoverPage,
    ProxyActionPayload,
    SignResult,
)
from app.services.proxy import ProxyError, proxy_service

router = APIRouter(prefix="/api/proxy", tags=["当班代签"])


def _fail(message: str) -> SignResult:
    return SignResult(ok=False, message=message)


@router.post("/grants", response_model=SignResult)
def grant_proxy(payload: GrantPayload) -> SignResult:
    try:
        grant = proxy_service.grant(
            payload.area, payload.shift, payload.trustee, payload.predecessor
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(ok=True, message="当班代签资格已生效", signing=grant)


@router.post("/submit", response_model=SignResult)
def submit(payload: ProxyActionPayload) -> SignResult:
    try:
        signing = proxy_service.submit(
            payload.operator, payload.area, payload.shift, payload.log_id
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(ok=True, message="代签请求已发起", signing=signing)


@router.post("/deliver", response_model=SignResult)
def deliver(payload: ProxyActionPayload) -> SignResult:
    try:
        signing = proxy_service.deliver(
            payload.operator, payload.area, payload.shift, payload.log_id
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(ok=True, message="签认已送出，等待签收答复", signing=signing)


@router.post("/sign", response_model=SignResult)
def sign(payload: ProxyActionPayload) -> SignResult:
    try:
        signing, receipt = proxy_service.sign(
            payload.operator,
            payload.area,
            payload.shift,
            payload.log_id,
            actual_signer=payload.remark,
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(
        ok=True,
        message="签收答复已登记，回执已生成",
        signing=signing,
        receipt=receipt,
    )


@router.get("/verify", response_model=dict)
def verify(log_id: int = Query(..., description="作业日志 id")) -> dict[str, Any]:
    try:
        return proxy_service.verify(log_id)
    except ProxyError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/collect", response_model=SignResult)
def collect(payload: ProxyActionPayload) -> SignResult:
    try:
        signing, receipt = proxy_service.collect(
            payload.operator, payload.area, payload.shift, payload.log_id
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(
        ok=True,
        message="收尾已领取，已按回执核对实际签收人",
        signing=signing,
        receipt=receipt,
    )


@router.post("/supplement", response_model=SignResult)
def supplement(payload: ProxyActionPayload) -> SignResult:
    try:
        record = proxy_service.supplement(
            payload.operator,
            payload.area,
            payload.shift,
            payload.log_id,
            payload.remark,
        )
    except ProxyError as exc:
        return _fail(str(exc))
    return SignResult(ok=True, message="接手补录已登记（每日志仅一笔）", receipt=record)


@router.get("/handover", response_model=HandoverPage)
def handover(
    area: str = Query(..., description="工区，例如 Z1"),
    shift: str = Query(..., description="班次，例如 夜班"),
) -> HandoverPage:
    page = proxy_service.handover(area, shift)
    return HandoverPage(**page)
