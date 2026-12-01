"""当班代签领域逻辑。

泵房夜班的作业日志原领班没有代办签认资格，调度把「当班代签」授予对应工区/班次的
受托人。本模块只负责代签这一条业务线，通用作业日志的登记/状态流转仍走
BaseModuleService，互不污染。

关键不变量（对应业务规则）：
1. 代签资格按 (工区, 班次) 发放，受托人只能在被授权的工区/班次内办理；Z2 的身份
   用于 Z1 一律按越权拒绝（同名也不行）。
2. 换手生效后旧受托人立即失效，不能再发起此前未送出的日志（L8 场景）。
3. 在途请求若最终签收，回执必须记录「实际签收人」和班次；同一次提交重试恢复时
   只能找回同一份回执，不会产生第二笔。
4. 每份日志的回执至多一笔，补录至多一笔。
"""
from __future__ import annotations

from typing import Any

from app.store import store

PROXY_MODULE = "proxy_state"
DAILY_MODULE = "daily_log"

# 代签请求生命周期
ST_SUBMITTED = "已提交"      # 已发起、尚未送出
ST_IN_FLIGHT = "在途"        # 已送出、等待签收答复
ST_SIGNED = "已签收"         # 收到签收答复，回执已生成
ST_COLLECTED = "已收尾"      # 新受托人从班组交班页领取收尾


class ProxyError(Exception):
    """业务规则不满足时抛出，路由层转成 ok=False 的可读回执。"""


class ProxyService:
    MODULE = PROXY_MODULE

    # ------------------------------------------------------------------ #
    # 台账访问
    # ------------------------------------------------------------------ #
    def _state(self) -> dict[str, Any]:
        rows = store.rows(PROXY_MODULE)
        if not rows:
            raise ProxyError("代签台账尚未初始化")
        return rows[0]

    @staticmethod
    def _next_id(state: dict[str, Any], bucket: str) -> int:
        state["seq"] = int(state.get("seq", 0)) + 1
        # 不同桶共用一个自增序列，保证跨表 id 不冲突、可排序
        return state["seq"]

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #
    @staticmethod
    def _find_log(log_id: int) -> dict[str, Any]:
        log = store.find(DAILY_MODULE, log_id)
        if log is None:
            raise ProxyError(f"作业日志 {log_id} 不存在或已归档")
        return log

    @staticmethod
    def _log_scope(log: dict[str, Any]) -> tuple[str, str]:
        area = str(log.get("工区") or "").strip()
        shift = str(log.get("班次") or "").strip()
        if not area or not shift:
            raise ProxyError(f"日志 {log.get('id')} 缺少工区/班次，无法办理代签")
        return area, shift

    def _active_grant(self, area: str, shift: str) -> dict[str, Any] | None:
        state = self._state()
        return next(
            (
                g
                for g in state["grants"]
                if g["area"] == area
                and g["shift"] == shift
                and g["active"]
            ),
            None,
        )

    def _signing_for_log(self, log_id: int) -> dict[str, Any] | None:
        state = self._state()
        return next(
            (s for s in state["signings"] if s["log_id"] == log_id),
            None,
        )

    def _authorize(self, operator: str, area: str, shift: str) -> dict[str, Any]:
        """校验办理人是否为该工区/班次当前在任受托人。同名但工区不同即越权。"""
        grant = self._active_grant(area, shift)
        if grant is None:
            raise ProxyError(f"工区 {area} {shift} 尚未发放当班代签资格")
        if grant["trustee"] != operator:
            raise ProxyError(
                f"越权：{operator} 不是工区 {area} {shift} 的在任受托人"
                f"（在任：{grant['trustee']}）"
            )
        return grant

    # ------------------------------------------------------------------ #
    # 1. 调度授权 / 换手
    # ------------------------------------------------------------------ #
    def grant(
        self, area: str, shift: str, trustee: str, predecessor: str | None
    ) -> dict[str, Any]:
        area = area.strip()
        shift = shift.strip()
        trustee = trustee.strip()
        if not area or not shift or not trustee:
            raise ProxyError("工区、班次、受托人不能为空")
        with store.edit(PROXY_MODULE):
            state = self._state()
            current = self._active_grant(area, shift)
            if current is not None:
                # 换手一经生效，旧受托人立即失去资格。
                if current["trustee"] == trustee:
                    # 重复授权同一人：幂等返回，不制造第二张资格单
                    return current
                current["active"] = False
                current["revoked_reason"] = "换手改派"
            record = {
                "id": self._next_id(state, "grants"),
                "area": area,
                "shift": shift,
                "trustee": trustee,
                "predecessor": predecessor
                or (current["trustee"] if current else None),
                "active": True,
                "revoked_reason": None,
            }
            state["grants"].append(record)
            return dict(record)

    # ------------------------------------------------------------------ #
    # 2. 发起代签（送出前的提交，幂等可恢复）
    # ------------------------------------------------------------------ #
    def submit(
        self, operator: str, area: str, shift: str, log_id: int
    ) -> dict[str, Any]:
        with store.edit(PROXY_MODULE):
            self._authorize(operator, area, shift)
            log = self._find_log(log_id)
            log_area, log_shift = self._log_scope(log)
            if (log_area, log_shift) != (area, shift):
                raise ProxyError(
                    f"日志 {log_id} 属于 {log_area} {log_shift}，"
                    f"不能用 {area} {shift} 的资格办理"
                )
            existing = self._signing_for_log(log_id)
            if existing is not None:
                # 同一次提交恢复：找回原请求（及其回执），不新建第二笔。
                return dict(existing)
            state = self._state()
            signing = {
                "id": self._next_id(state, "signings"),
                "log_id": log_id,
                "log_code": log.get("登记编号"),
                "area": area,
                "shift": shift,
                "handler": operator,          # 实际办理人（受托人）
                "handler_grant_id": self._active_grant(area, shift)["id"],
                "status": ST_SUBMITTED,
                "in_flight": False,
                "receipt_id": None,
                "supplement_id": None,
            }
            state["signings"].append(signing)
            return dict(signing)

    # ------------------------------------------------------------------ #
    # 3. 送出（进入在途，等待签收答复）
    # ------------------------------------------------------------------ #
    def deliver(
        self, operator: str, area: str, shift: str, log_id: int
    ) -> dict[str, Any]:
        with store.edit(PROXY_MODULE):
            self._authorize(operator, area, shift)
            signing = self._signing_for_log(log_id)
            if signing is None:
                raise ProxyError(f"日志 {log_id} 尚未发起代签，无法送出")
            if signing["status"] in (ST_SIGNED, ST_COLLECTED):
                # 已签收/已收尾，送出无意义，幂等返回现状。
                return dict(signing)
            if signing["status"] == ST_IN_FLIGHT:
                return dict(signing)
            if signing["handler"] != operator:
                raise ProxyError(
                    f"日志 {log_id} 由 {signing['handler']} 发起，"
                    f"{operator} 无权送出"
                )
            signing["status"] = ST_IN_FLIGHT
            signing["in_flight"] = True
            return dict(signing)

    # ------------------------------------------------------------------ #
    # 4. 签收答复：生成（或找回）唯一回执，记录实际签收人与班次
    # ------------------------------------------------------------------ #
    def sign(
        self,
        operator: str,
        area: str,
        shift: str,
        log_id: int,
        actual_signer: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with store.edit(PROXY_MODULE):
            self._authorize(operator, area, shift)
            signing = self._signing_for_log(log_id)
            if signing is None:
                raise ProxyError(f"日志 {log_id} 尚未发起代签，无法签收")
            state = self._state()
            existing = next(
                (
                    r
                    for r in state["receipts"]
                    if r["log_id"] == log_id
                ),
                None,
            )
            if existing is not None:
                # 同一次提交恢复时只能找回一份回执：直接返回原回执。
                return dict(signing), dict(existing)
            if signing["status"] != ST_IN_FLIGHT:
                raise ProxyError(
                    f"日志 {log_id} 当前为「{signing['status']}」，"
                    "只有在途请求才能签收"
                )
            receipt = {
                "id": self._next_id(state, "receipts"),
                "signing_id": signing["id"],
                "log_id": log_id,
                "log_code": signing["log_code"],
                "area": area,
                "shift": shift,                 # 回执保留班次
                "handler": signing["handler"],  # 实际办理人
                "actual_signer": (actual_signer or operator).strip(),  # 实际签收人
            }
            state["receipts"].append(receipt)
            signing["status"] = ST_SIGNED
            signing["in_flight"] = False
            signing["receipt_id"] = receipt["id"]
            handler = signing["handler"]
            signer = receipt["actual_signer"]

        # 代签台账已提交，再用独立事务同步作业日志主状态。
        # 不能在 proxy_state 事务里直接改 daily_log：那是另一条连接的只读快照，
        # 改动不会落库；嵌套 BEGIN IMMEDIATE 还会相互持锁。
        with store.edit(DAILY_MODULE):
            log = self._find_log(log_id)
            log["status"] = "已确认"
            log["pending"] = False
            log["代签办理人"] = handler
            log["实际签收人"] = signer
        return dict(signing), dict(receipt)

    # ------------------------------------------------------------------ #
    # 5. 收尾前核对：办理归属 + 在途是否仍占用
    # ------------------------------------------------------------------ #
    def verify(self, log_id: int) -> dict[str, Any]:
        with store.edit(PROXY_MODULE):
            log = self._find_log(log_id)
            signing = self._signing_for_log(log_id)
            if signing is None:
                return {
                    "log_id": log_id,
                    "log_code": log.get("登记编号"),
                    "handled": False,
                    "handler": None,
                    "status": None,
                    "in_flight": False,
                    "occupied": False,
                    "receipt": None,
                    "available_actions": self._available_actions(log, None),
                }
            state = self._state()
            receipt = next(
                (r for r in state["receipts"] if r["id"] == signing["receipt_id"]),
                None,
            )
            occupied = signing["status"] == ST_IN_FLIGHT
            return {
                "log_id": log_id,
                "log_code": signing["log_code"],
                "handled": True,
                "handler": signing["handler"],
                "handler_grant_id": signing["handler_grant_id"],
                "status": signing["status"],
                "in_flight": occupied,
                "occupied": occupied,
                "receipt": dict(receipt) if receipt else None,
                "available_actions": self._available_actions(log, signing),
            }

    # ------------------------------------------------------------------ #
    # 6. 新受托人从班组交班页领取 L7 收尾（必须已有回执）
    # ------------------------------------------------------------------ #
    def collect(
        self, operator: str, area: str, shift: str, log_id: int
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with store.edit(PROXY_MODULE):
            self._authorize(operator, area, shift)
            signing = self._signing_for_log(log_id)
            if signing is None:
                raise ProxyError(f"日志 {log_id} 没有可领取的代签请求")
            state = self._state()
            receipt = next(
                (r for r in state["receipts"] if r["id"] == signing["receipt_id"]),
                None,
            )
            if receipt is None:
                raise ProxyError(
                    f"日志 {log_id} 尚无签收回执，在途签认仍占用该项，不能收尾"
                )
            if signing["status"] == ST_COLLECTED:
                # 重复领取幂等，返回同一笔，不产生新记录。
                return dict(signing), dict(receipt)
            signing["status"] = ST_COLLECTED
            signing["collected_by"] = operator
            return dict(signing), dict(receipt)

    # ------------------------------------------------------------------ #
    # 7. L8 接手补录：独立于 L7，在任受托人即可补录，每份日志至多一笔
    # ------------------------------------------------------------------ #
    def supplement(
        self, operator: str, area: str, shift: str, log_id: int, remark: str | None
    ) -> dict[str, Any]:
        with store.edit(PROXY_MODULE):
            self._authorize(operator, area, shift)
            log = self._find_log(log_id)
            log_area, log_shift = self._log_scope(log)
            if (log_area, log_shift) != (area, shift):
                raise ProxyError(
                    f"日志 {log_id} 属于 {log_area} {log_shift}，不能跨工区/班次补录"
                )
            signing = self._signing_for_log(log_id)
            if signing is not None and signing.get("supplement_id") is not None:
                state = self._state()
                existing = next(
                    (
                        r
                        for r in state["receipts"]
                        if r["id"] == signing["supplement_id"]
                    ),
                    None,
                )
                # 补录也只保留一笔：重复提交找回原补录。
                return dict(existing) if existing else dict(signing)
            state = self._state()
            record = {
                "id": self._next_id(state, "receipts"),
                "signing_id": signing["id"] if signing else None,
                "log_id": log_id,
                "log_code": log.get("登记编号"),
                "area": area,
                "shift": shift,
                "handler": operator,
                "actual_signer": None,
                "kind": "补录",
                "remark": remark or "接手补录",
            }
            state["receipts"].append(record)
            if signing is None:
                signing = {
                    "id": self._next_id(state, "signings"),
                    "log_id": log_id,
                    "log_code": log.get("登记编号"),
                    "area": area,
                    "shift": shift,
                    "handler": operator,
                    "handler_grant_id": self._active_grant(area, shift)["id"],
                    "status": "补录",
                    "in_flight": False,
                    "receipt_id": None,
                    "supplement_id": record["id"],
                }
                state["signings"].append(signing)
            else:
                signing["supplement_id"] = record["id"]
            return dict(record)

    # ------------------------------------------------------------------ #
    # 班组交班页面
    # ------------------------------------------------------------------ #
    def handover(self, area: str, shift: str) -> dict[str, Any]:
        with store.edit(PROXY_MODULE):
            state = self._state()
            grants = [
                dict(g)
                for g in state["grants"]
                if g["area"] == area and g["shift"] == shift
            ]
            signings = [
                dict(s)
                for s in state["signings"]
                if s["area"] == area and s["shift"] == shift
            ]
            receipts = [
                dict(r)
                for r in state["receipts"]
                if r["area"] == area and r["shift"] == shift
            ]
            logs = [
                dict(row)
                for row in store.rows(DAILY_MODULE)
                if str(row.get("工区") or "") == area
                and str(row.get("班次") or "") == shift
            ]
            return {
                "area": area,
                "shift": shift,
                "grants": grants,
                "signings": signings,
                "receipts": receipts,
                "logs": logs,
            }

    # ------------------------------------------------------------------ #
    # 可执行动作提示（供核对接口与前端使用）
    # ------------------------------------------------------------------ #
    def _available_actions(
        self, log: dict[str, Any], signing: dict[str, Any] | None
    ) -> list[str]:
        if signing is None:
            return ["发起代签", "接手补录"]
        status = signing["status"]
        if status == ST_SUBMITTED:
            return ["送出签认"]
        if status == ST_IN_FLIGHT:
            return ["等待签收"]            # 在途占用，不能收尾/补录
        if status == ST_SIGNED:
            return ["收尾领取"]
        if status == ST_COLLECTED:
            # 已签收且已收尾：该日志闭环，无剩余动作（补录只针对未签收日志）。
            return []
        if status == "补录":
            return []
        return []


proxy_service = ProxyService()
