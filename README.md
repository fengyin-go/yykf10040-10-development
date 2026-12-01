# 施工作业日志台

施工员、监理和项目经理协同填报每日作业日志、核对工序验收、追踪材料进场与设备调度。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 作业日志 | `daily_log` | 日志 | 施工日期、施工部位、作业内容 |
| 材料进场 | `material_in` | 材料进场 | 材料名称、规格型号、进场数量 |
| 设备调度 | `equipment` | 设备 | 设备名称、设备型号、调度时间 |
| 工序验收 | `inspection` | 工序验收 | 工序名称、验收日期、验收结果 |
| 安全检查 | `safety` | 安全检查 | 检查日期、检查部位、隐患描述 |
| 班组登记 | `worker` | 班组 | 班组名称、值班日期、出勤人数 |
| 砼浇筑记录 | `concrete` | 砼浇筑 | 浇筑部位、浇筑方量、配合比编号 |
| 钢筋验收 | `rebar` | 钢筋验收 | 验收部位、规格等级、绑扎间距 |
| 模板拆除 | `formwork` | 模板拆除 | 拆除部位、浇筑日期、养护天数 |
| 检测报告 | `test_report` | 检测报告 | 报告编号、检测项目、检测结果 |
| 变更签证 | `change_order` | 变更签证 | 变更内容、变更原因、工程量增减 |
| 气象观测 | `weather_log` | 气象观测 | 观测时间、温度读数、风速等级 |
| 余料退场 | `material_out` | 余料退场 | 材料名称、退场数量、退场原因 |
| 节点计划 | `milestone` | 节点计划 | 节点名称、计划日期、实际日期 |
| 现场影像 | `photo_log` | 现场影像 | 拍摄日期、拍摄部位、影像描述 |
| 分包管理 | `subcontractor` | 分包管理 | 分包单位、承包范围、进场日期 |
| 工器具领用 | `tooling` | 工器具 | 工具名称、规格型号、领用数量 |
| 止水节点 | `water_stop` | 止水节点 | 节点部位、止水材料、施工日期 |
| 整改记录 | `rectify` | 整改记录 | 整改事项、责任班组、整改期限 |
| 竣工移交 | `completion` | 竣工移交 | 移交项目、移交日期、接收单位 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 当班代签（泵房夜班日志）

领班没有代办签认资格时，由调度把「当班代签」授予对应**工区 + 班次**的受托人，
领班据此对当夜作业日志办理代签；班组交班时按代签回执核对实际签收人。该业务线独立
于通用模块，领域逻辑在 `app/services/proxy.py`，路由在 `app/routers/proxy.py`，
台账落在 `proxy_state`（不作为通用业务模块暴露）。

| 接口 | 说明 |
| --- | --- |
| `POST /api/proxy/grants` | 调度授权/换手改派；换手生效后旧受托人立即失效 |
| `POST /api/proxy/submit` | 在任受托人发起代签（重复提交幂等，找回同一请求） |
| `POST /api/proxy/deliver` | 送出签认，进入在途，等待签收答复 |
| `POST /api/proxy/sign` | 签收登记，生成唯一回执（含实际签收人、班次）；重复签收找回原回执 |
| `GET  /api/proxy/verify?log_id=` | 收尾前核对：办理归属、在途是否仍占用、可执行动作 |
| `POST /api/proxy/collect` | 从班组交班页领取收尾（在途无回执时拒绝） |
| `POST /api/proxy/supplement` | 接手补录，独立于其他日志，每日志仅一笔 |
| `GET  /api/proxy/handover?area=&shift=` | 班组交班页面，同步资格、请求、回执与日志 |

规则要点：

- 资格按 `(工区, 班次)` 绑定，跨工区/班次一律越权（同名也拒绝，例如 Z2 领班不能办 Z1）。
- 换手生效后旧领班不能再发起此前未送出的日志；已在途的请求不受影响，继续等签收。
- 每份日志的签收回执至多一笔、补录至多一笔；同一次提交恢复只找回原笔，不产生第二条。
- 带工区/班次的作业日志经通用动作接口 `POST /api/daily_log/{id}/actions` 办理时，
  需携带 `operator/area/shift`，由 `DailyLogService` 做同一套受托人资格校验。
- 场景回归：`backend/tests/test_proxy_scenario.py`（服务层）与
  `backend/tests/test_proxy_http.py`（真实 HTTP 端到端），均可用 `python -I` 直接运行。
