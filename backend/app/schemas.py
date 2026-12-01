"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 作业日志的代签相关动作需要携带办理人身份与工区/班次，做受托人资格校验。
    operator: str | None = None
    area: str | None = None
    shift: str | None = None


class GrantPayload(BaseModel):
    """调度把某个工区/班次的代签资格授予受托人（可同时收回前任）。"""
    area: str = Field(..., description="工区，例如 Z1")
    shift: str = Field(..., description="班次，例如 夜班")
    trustee: str = Field(..., description="受托人（领班）标识")
    predecessor: str | None = Field(default=None, description="被收回资格的旧领班，用于换手")


class ProxyActionPayload(BaseModel):
    """代签/补录/领取等动作的统一入参，带办理人身份与工区班次。"""
    operator: str = Field(..., description="办理人标识（领班身份）")
    area: str = Field(..., description="办理人主张的工区")
    shift: str = Field(..., description="办理人主张的班次")
    log_id: int = Field(..., description="作业日志 id")
    remark: str | None = None


class SignResult(BaseModel):
    ok: bool
    message: str
    signing: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    entry: dict[str, Any] | None = None


class HandoverPage(BaseModel):
    """班组交班页面：代签资格、在途/已签收请求、回执与日志核对信息。"""
    area: str
    shift: str
    grants: list[dict[str, Any]]
    signings: list[dict[str, Any]]
    receipts: list[dict[str, Any]]
    logs: list[dict[str, Any]]
