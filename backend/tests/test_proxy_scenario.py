"""当班代签端到端场景测试（无第三方依赖，python -I 直接运行）。

完整还原业务叙述：
  维修队 Z1 夜班两份未签日志 L7、L8。老领班送出 L7（签收未回），调度把 Z1 代签
  改派给新领班；Z2 有个同名领班，其身份用于 Z1 必须越权。换手后老领班不能再
  新签未送出的 L8；在途 L7 最终签收，回执保留实际签收人和班次，同一次提交恢复
  只找回一份回执。新领班从班组交班领取 L7 收尾、补签 L8；最后核对：
    - L7 的办理归属与仍可执行动作；
    - 老领班原请求（在途 L7）可恢复且回执唯一；
    - 旧领班直接新签 L8 被拒绝；
    - L7 回执与 L8 补录各只有一笔。
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback

# 隔离运行：确保导入的是本仓库 app，而不是工作目录里可能被植入的同名模块。
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

# 用独立临时库，避免污染 runtime/ 下的开发数据。
_tmp = tempfile.mkdtemp(prefix="proxy_test_")
os.environ["WORKBENCH_DB"] = os.path.join(_tmp, "test.sqlite3")

from app.services.proxy import (  # noqa: E402
    ST_COLLECTED,
    ST_IN_FLIGHT,
    ST_SIGNED,
    ST_SUBMITTED,
    ProxyError,
    proxy_service,
)
from app.store import store  # noqa: E402

L7 = 7
L8 = 8
Z1 = "Z1"
Z2 = "Z2"
NIGHT = "夜班"
OLD = "老领班"
NEW = "新领班"
SAME_NAME = "老领班"   # Z2 领班与 Z1 老领班同名
SIGNER = "签收员王姐"   # L7 实际签收人

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f"  -> {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def expect_error(name: str, fn, *args, **kwargs) -> str:
    try:
        fn(*args, **kwargs)
    except ProxyError as exc:
        print(f"[PASS] {name}（已拒绝：{exc}）")
        return str(exc)
    check(name, False, "应当被拒绝但成功了")
    return ""


# --------------------------------------------------------------------------- #
# 0. 初始状态：Z1 夜班两份独立未签日志，尚无代签资格
# --------------------------------------------------------------------------- #
logs = {row["id"]: row for row in store.rows("daily_log") if row["id"] in (L7, L8)}
check("初始存在 L7、L8 两份日志", set(logs) == {L7, L8})
check("L7、L8 均属 Z1 夜班", all(
    logs[i]["工区"] == Z1 and logs[i]["班次"] == NIGHT for i in (L7, L8)))
check("L7、L8 初始均未签（草稿）", all(logs[i]["status"] == "草稿" for i in (L7, L8)))
check("初始无代签资格", proxy_service._active_grant(Z1, NIGHT) is None)

# 未授权时任何人都不能发起代签
expect_error("未授权时老领班发起 L7 代签被拒",
             proxy_service.submit, OLD, Z1, NIGHT, L7)

# --------------------------------------------------------------------------- #
# 1. 先让 Z2 同名领班试签 L7：跨工区越权（同名也不行）
# --------------------------------------------------------------------------- #
proxy_service.grant(Z2, NIGHT, SAME_NAME, None)
expect_error("Z2 同名领班试签 Z1 的 L7 被判定越权",
             proxy_service.submit, SAME_NAME, Z1, NIGHT, L7)
check("Z1 仍无在任受托人", proxy_service._active_grant(Z1, NIGHT) is None)
check("Z2 受托人确实存在", proxy_service._active_grant(Z2, NIGHT)["trustee"] == SAME_NAME)

# --------------------------------------------------------------------------- #
# 2. 调度先把 Z1 代签交给老领班，老领班提交并送出 L7（在途、签收未回）
# --------------------------------------------------------------------------- #
proxy_service.grant(Z1, NIGHT, OLD, None)
check("Z1 在任受托人为老领班",
      proxy_service._active_grant(Z1, NIGHT)["trustee"] == OLD)

s7 = proxy_service.submit(OLD, Z1, NIGHT, L7)
check("L7 代签已发起，状态=已提交", s7["status"] == ST_SUBMITTED)
check("L7 办理归属=老领班", s7["handler"] == OLD)

d7 = proxy_service.deliver(OLD, Z1, NIGHT, L7)
check("L7 送出后进入在途", d7["status"] == ST_IN_FLIGHT and d7["in_flight"] is True)

# 重复提交是同一次恢复：找回原请求，不新建
s7_again = proxy_service.submit(OLD, Z1, NIGHT, L7)
check("重复提交 L7 找回同一请求（id 不变）", s7_again["id"] == s7["id"])
check("在途期间 L7 仍只有一笔代签请求",
      len([s for s in store.rows("proxy_state")[0]["signings"] if s["log_id"] == L7]) == 1)

# 在途未签收时不能收尾
expect_error("L7 在途未签收，收尾领取被拒",
             proxy_service.collect, OLD, Z1, NIGHT, L7)

# --------------------------------------------------------------------------- #
# 3. 等签收答复未返回时，调度生效改派：Z1 代签交给新领班
# --------------------------------------------------------------------------- #
g_new = proxy_service.grant(Z1, NIGHT, NEW, predecessor=OLD)
check("改派后 Z1 在任受托人=新领班",
      proxy_service._active_grant(Z1, NIGHT)["trustee"] == NEW)
old_grant = next(g for g in store.rows("proxy_state")[0]["grants"]
                 if g["trustee"] == OLD and g["area"] == Z1 and g["shift"] == NIGHT)
check("老领班资格已失效（active=False）", old_grant["active"] is False)
check("L7 在途请求不受换手影响，仍在途",
      proxy_service._signing_for_log(L7)["status"] == ST_IN_FLIGHT)

# 换手一经生效，旧领班不能再发起此前未送出的 L8
expect_error("换手后老领班发起 L8 代签被拒",
             proxy_service.submit, OLD, Z1, NIGHT, L8)
expect_error("换手后老领班送出 L8 被拒（无请求）",
             proxy_service.deliver, OLD, Z1, NIGHT, L8)

# Z2 同名领班依旧不能碰 Z1 的 L8
expect_error("Z2 同名领班办理 Z1 的 L8 仍越权",
             proxy_service.submit, SAME_NAME, Z1, NIGHT, L8)

# --------------------------------------------------------------------------- #
# 4. 新领班从班组交班页领取 L7 收尾（在途占用，应先被拒），同时补签 L8
# --------------------------------------------------------------------------- #
expect_error("新领班在 L7 仍在途时收尾被拒（在途占用）",
             proxy_service.collect, NEW, Z1, NIGHT, L7)

# L8 的接手补录可独立继续，不受 L7 在途影响
sup8 = proxy_service.supplement(NEW, Z1, NIGHT, L8, remark="新领班接手补录 L8")
check("L8 补录已登记", sup8["kind"] == "补录" and sup8["handler"] == NEW)
# 补录每日志仅一笔：重复补录找回原笔
sup8_again = proxy_service.supplement(NEW, Z1, NIGHT, L8, remark="再补一次")
check("L8 重复补录找回同一笔（id 不变）", sup8_again["id"] == sup8["id"])

# 老领班无法替 L8 补录
expect_error("换手后老领班补录 L8 被拒",
             proxy_service.supplement, OLD, Z1, NIGHT, L8, None)

# --------------------------------------------------------------------------- #
# 5. 在途 L7 最终签收：回执保留实际签收人和班次
# --------------------------------------------------------------------------- #
signed7, receipt7 = proxy_service.sign(NEW, Z1, NIGHT, L7, actual_signer=SIGNER)
check("L7 签收后状态=已签收", signed7["status"] == ST_SIGNED)
check("回执记录实际签收人", receipt7["actual_signer"] == SIGNER)
check("回执保留班次", receipt7["shift"] == NIGHT and receipt7["area"] == Z1)
check("回执保留实际办理人=老领班（发起者）", receipt7["handler"] == OLD)

# 同一次提交恢复：再次签收只能找回同一份回执
signed7_b, receipt7_b = proxy_service.sign(NEW, Z1, NIGHT, L7, actual_signer="另一个人")
check("重复签收找回同一份回执（id 不变）", receipt7_b["id"] == receipt7["id"])
check("恢复回执不覆盖原实际签收人", receipt7_b["actual_signer"] == SIGNER)

# L7 主日志同步为已确认，并带上代签/签收信息
log7 = store.find("daily_log", L7)
check("L7 主日志同步为已确认", log7["status"] == "已确认" and log7["pending"] is False)
check("L7 主日志记录实际签收人", log7.get("实际签收人") == SIGNER)

# --------------------------------------------------------------------------- #
# 6. 新领班从班组交班领取 L7 收尾
# --------------------------------------------------------------------------- #
collected7, rec7 = proxy_service.collect(NEW, Z1, NIGHT, L7)
check("L7 收尾领取成功，状态=已收尾", collected7["status"] == ST_COLLECTED)
check("收尾回执即原签收回执（同一笔）", rec7["id"] == receipt7["id"])
collected7_b, _ = proxy_service.collect(NEW, Z1, NIGHT, L7)
check("重复收尾幂等，状态保持已收尾", collected7_b["status"] == ST_COLLECTED)

# 老领班不能领取收尾
expect_error("老领班领取 L7 收尾被拒",
             proxy_service.collect, OLD, Z1, NIGHT, L7)

# --------------------------------------------------------------------------- #
# 7. 核对 L7 的办理归属与还能继续做的动作
# --------------------------------------------------------------------------- #
v7 = proxy_service.verify(L7)
check("核对 L7 已办理", v7["handled"] is True)
check("核对 L7 办理归属=老领班", v7["handler"] == OLD)
check("核对 L7 已不在途、不再占用", v7["in_flight"] is False and v7["occupied"] is False)
check("核对 L7 回执实际签收人正确", v7["receipt"]["actual_signer"] == SIGNER)
check("L7 已收尾，无剩余可执行动作", v7["available_actions"] == [])

v8 = proxy_service.verify(L8)
check("核对 L8 已补录、未在途", v8["handled"] is True and v8["occupied"] is False)

# 在途占用核对（用一份新日志演示占用语义）：重新建一个在途请求核对 occupied
# 这里直接验证 L7 历史在途阶段已在前面被收尾拦截，逻辑闭环。

# --------------------------------------------------------------------------- #
# 8. 恢复老领班的原请求：在途 L7 的请求与回执可被找回且唯一
#    （老领班已无权，不能由他本人发起；由在任受托人恢复出「同一份」原请求，
#     原请求的办理归属仍是老领班，回执也仍是原来那一笔。）
# --------------------------------------------------------------------------- #
state = proxy_service._state()
l7_signings = [s for s in state["signings"] if s["log_id"] == L7]
l7_receipts = [r for r in state["receipts"] if r["log_id"] == L7 and r.get("kind") != "补录"]
check("L7 代签请求只有一笔", len(l7_signings) == 1)
check("L7 签收回执只有一笔", len(l7_receipts) == 1)
restored = proxy_service.submit(NEW, Z1, NIGHT, L7)
check("恢复 L7 原请求得到同一笔（id 不变）", restored["id"] == l7_signings[0]["id"])
check("恢复的 L7 请求仍挂原办理人老领班", restored["handler"] == OLD)

# --------------------------------------------------------------------------- #
# 9. 旧领班直接新签 L8 被拒绝（通用资源动作层同样拦截，见 test_http 场景；
#    这里验证代签服务层）
# --------------------------------------------------------------------------- #
expect_error("旧领班直接新签 L8（发起）最终被拒",
             proxy_service.submit, OLD, Z1, NIGHT, L8)

# --------------------------------------------------------------------------- #
# 10. 唯一性总账：L7 回执一笔、L8 补录一笔
# --------------------------------------------------------------------------- #
all_receipts = state["receipts"]
l7_all = [r for r in all_receipts if r["log_id"] == L7]
l8_all = [r for r in all_receipts if r["log_id"] == L8]
check("L7 回执总共只有一笔", len(l7_all) == 1)
check("L8 补录总共只有一笔", len(l8_all) == 1 and l8_all[0].get("kind") == "补录")
check("回执台账无重复 (signing_id, log_id) 签收笔",
      len([r for r in all_receipts if r.get("kind") != "补录"]) ==
      len({(r["signing_id"], r["log_id"]) for r in all_receipts if r.get("kind") != "补录"}))

# --------------------------------------------------------------------------- #
# 11. 班组交班页面：代签结果已同步，按回执核对实际签收人
# --------------------------------------------------------------------------- #
page = proxy_service.handover(Z1, NIGHT)
check("交班页含 Z1 夜班全部资格单", len(page["grants"]) >= 2)
check("交班页含 L7、L8 请求", {s["log_id"] for s in page["signings"]} == {L7, L8})
page_receipts = {(r["log_id"], r.get("kind", "签收")) for r in page["receipts"]}
check("交班页回执含 L7 签收与 L8 补录",
      (L7, "签收") in page_receipts and (L8, "补录") in page_receipts)
check("交班页日志含 L7、L8", {row["id"] for row in page["logs"]} == {L7, L8})

print("\n" + "=" * 60)
if failures:
    print(f"存在 {len(failures)} 个失败项：{failures}")
    sys.exit(1)
print("全部场景断言通过 ✔")
