"""HTTP 端到端测试：启动真实 uvicorn，用标准库 urllib 走完整请求/响应。

覆盖：
  - /api/proxy/* 授权换手、提交、送出、签收、核对、收尾、补录、交班页；
  - 通用资源动作 POST /api/daily_log/{id}/actions 携带身份后的代签资格拦截
    （旧领班换手后直接新签 L8 被拒）；
  - 404：proxy_state 不作为通用模块暴露。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(BACKEND, ".venv", "bin", "python")
BASE = "http://127.0.0.1:8011"

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {name}"
          + (f"  -> {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def call(method: str, path: str, payload: dict | None = None):
    # 查询串里的中文需要百分号编码，请求体始终是 UTF-8 JSON。
    if "?" in path:
        base, query = path.split("?", 1)
        path = base + "?" + urllib.parse.urlencode(
            urllib.parse.parse_qsl(query)
        )
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def wait_health(proc: subprocess.Popen) -> None:
    for _ in range(50):
        try:
            status, body = call("GET", "/api/health")
            if status == 200 and body.get("ok"):
                return
        except Exception:
            pass
        time.sleep(0.2)
    proc.kill()
    raise RuntimeError("后端未在预期时间内就绪")


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="proxy_http_")
    db = os.path.join(tmp, "http.sqlite3")
    env = dict(os.environ, WORKBENCH_DB=db)
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8011"],
        cwd=BACKEND, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_health(proc)

        # proxy_state 不是通用模块
        code, _ = call("GET", "/api/proxy_state")
        check("proxy_state 不作为通用模块暴露(404)", code == 404)

        # Z2 同名领班先取得 Z2 资格，再试签 Z1 的 L7 -> 越权
        call("POST", "/api/proxy/grants",
             {"area": "Z2", "shift": "夜班", "trustee": "老领班"})
        code, body = call("POST", "/api/proxy/submit",
                          {"operator": "老领班", "area": "Z1", "shift": "夜班", "log_id": 7})
        check("Z2 同名领班试签 Z1 L7 被拒", code == 200 and body["ok"] is False)

        # 老领班取得 Z1 资格，提交并送出 L7
        call("POST", "/api/proxy/grants",
             {"area": "Z1", "shift": "夜班", "trustee": "老领班"})
        code, body = call("POST", "/api/proxy/submit",
                          {"operator": "老领班", "area": "Z1", "shift": "夜班", "log_id": 7})
        check("老领班发起 L7 成功", body["ok"] and body["signing"]["handler"] == "老领班")
        code, body = call("POST", "/api/proxy/deliver",
                          {"operator": "老领班", "area": "Z1", "shift": "夜班", "log_id": 7})
        check("L7 送出进入在途", body["signing"]["status"] == "在途")

        # 在途未签收，收尾被拒
        code, body = call("POST", "/api/proxy/collect",
                          {"operator": "老领班", "area": "Z1", "shift": "夜班", "log_id": 7})
        check("在途 L7 收尾被拒", body["ok"] is False)

        # 等签收未返回时改派给新领班
        code, body = call("POST", "/api/proxy/grants",
                          {"area": "Z1", "shift": "夜班", "trustee": "新领班",
                           "predecessor": "老领班"})
        check("改派生效，在任=新领班", body["ok"] and body["signing"]["trustee"] == "新领班")

        # 旧领班通过通用资源动作直接新签 L8 -> 被拒（携带身份）
        code, body = call("POST", "/api/daily_log/8/actions",
                          {"action": "提交日志", "operator": "老领班",
                           "area": "Z1", "shift": "夜班"})
        check("旧领班经通用动作新签 L8 被拒", body["ok"] is False and "越权" in body["message"],
              body.get("message", ""))

        # 新领班经通用动作对 L8 操作（资格内）应放行
        code, body = call("POST", "/api/daily_log/8/actions",
                          {"action": "提交确认", "operator": "新领班",
                           "area": "Z1", "shift": "夜班"})
        check("新领班资格内动作放行", body["ok"] is True)

        # 新领班补录 L8
        code, body = call("POST", "/api/proxy/supplement",
                          {"operator": "新领班", "area": "Z1", "shift": "夜班",
                           "log_id": 8, "remark": "新领班补录"})
        check("L8 补录成功", body["ok"] and body["receipt"]["kind"] == "补录")

        # L7 最终签收（实际签收人）
        code, body = call("POST", "/api/proxy/sign",
                          {"operator": "新领班", "area": "Z1", "shift": "夜班",
                           "log_id": 7, "remark": "签收员王姐"})
        check("L7 签收成功且回执含实际签收人/班次",
              body["ok"] and body["receipt"]["actual_signer"] == "签收员王姐"
              and body["receipt"]["shift"] == "夜班")

        # 重复签收 -> 同一回执
        code, body2 = call("POST", "/api/proxy/sign",
                           {"operator": "新领班", "area": "Z1", "shift": "夜班",
                            "log_id": 7, "remark": "别人"})
        check("重复签收找回同一回执", body2["receipt"]["id"] == body["receipt"]["id"])

        # 主日志同步已确认
        _, log7 = call("GET", "/api/daily_log/7")
        check("L7 主日志已确认并记录签收人",
              log7["status"] == "已确认" and log7.get("实际签收人") == "签收员王姐")

        # 核对接口（签收后、收尾前：办理归属=老领班，不在途，剩余动作=收尾领取）
        _, v = call("GET", "/api/proxy/verify?log_id=7")
        check("核对 L7 办理归属=老领班、不在途、可收尾",
              v["handler"] == "老领班" and v["occupied"] is False
              and v["available_actions"] == ["收尾领取"])

        # 收尾领取
        code, body = call("POST", "/api/proxy/collect",
                          {"operator": "新领班", "area": "Z1", "shift": "夜班", "log_id": 7})
        check("新领班收尾 L7 成功", body["ok"] and body["signing"]["status"] == "已收尾")

        # 交班页
        _, page = call("GET", "/api/proxy/handover?area=Z1&shift=夜班")
        kinds = {(r["log_id"], r.get("kind", "签收")) for r in page["receipts"]}
        check("交班页同步 L7 签收回执与 L8 补录",
              (7, "签收") in kinds and (8, "补录") in kinds)
        check("交班页 L7 回执仅一笔、L8 补录仅一笔",
              len([r for r in page["receipts"] if r["log_id"] == 7]) == 1
              and len([r for r in page["receipts"] if r["log_id"] == 8]) == 1)
    finally:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=10)

    print("\n" + "=" * 60)
    if failures:
        print(f"HTTP 测试 {len(failures)} 项失败：{failures}")
        return 1
    print("HTTP 端到端全部通过 ✔")
    return 0


if __name__ == "__main__":
    sys.exit(main())
