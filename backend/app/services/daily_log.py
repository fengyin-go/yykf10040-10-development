"""作业日志领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

作业日志额外承载「当班代签」的资格约束：属于某工区/班次的日志，一旦调度把代签
资格换手给新受托人，旧领班即失去发起资格，不能再对尚未送出的日志发起签认
（典型场景：Z1 老领班换手后不能新签 L8）。在途请求（L7）不受换手影响，继续
等待签收，由专用代签接口办理，不走这里的拦截。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.proxy import ProxyError, proxy_service
from app.store import store


class DailyLogService(BaseModuleService):
    MODULE = "daily_log"
    ENTITY = "日志"
    OPERATION_TERM = "提交日志"
    ACTION_HOLD = None
    LIST_FIELDS = ["施工日期", "施工部位", "作业内容", "施工条件", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["施工日期", "施工部位", "作业内容"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交日志": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        reason = self._proxy_guard_reason(entry_id, action, context)
        if reason is not None:
            return None, reason
        return super()._run_action(entry_id, action, context)

    def _proxy_guard_reason(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any],
    ) -> str | None:
        """带工区/班次的日志做代签资格校验；不满足资格返回拒绝原因，否则 None。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return f"{self.ENTITY} {entry_id} 不存在或已归档"
        area = str(entry.get("工区") or "").strip()
        shift = str(entry.get("班次") or "").strip()
        # 普通样例日志没有工区/班次，沿用通用流程，不受代签约束。
        if not area or not shift:
            return None
        # 撤回是负向操作，不属于代签发起，不拦截。
        if action in self.NEGATIVE_ACTIONS:
            return None

        operator = (context.get("operator") or "").strip()
        claimed_area = (context.get("area") or area).strip()
        claimed_shift = (context.get("shift") or shift).strip()
        if not operator:
            return (
                f"日志 {entry_id} 属于 {area} {shift}，办理代签类动作必须携带"
                "办理人身份（operator）"
            )
        if (claimed_area, claimed_shift) != (area, shift):
            return (
                f"日志 {entry_id} 属于 {area} {shift}，"
                f"不能用 {claimed_area} {claimed_shift} 的身份办理"
            )
        try:
            # 换手生效后旧领班走到这里：越权，拒绝新签（如未送出的 L8）。
            proxy_service._authorize(operator, area, shift)
        except ProxyError as exc:
            return str(exc)
        return None
