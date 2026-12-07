# 清道 · 冰壶场赛道扫冰试滑复勘

松渚冰壶馆的 4 人冰务班负责两张赛道的开赛前管护。扫冰后需要复查局部摩擦，旧流程依赖手写补扫范围、相互无法对齐的传感器录测、裁判口头交接。本纯后端把场地边界坐标、开赛轮次、扫片试石、补扫流转和裁判证据集中到底册。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18600/health
```

HTTP 网关、API、数据库端口依次为 18600、19600、18100，均绑定回环。接口在 `GET /openapi.json`。用 `POST /auth/login` 提交用户名和密码，使用响应的 Bearer token 访问业务。

| 用户 | 演示密码 | 操作 |
|---|---|---|
| admin | admin-wangxu-demo | 建赛次、登洁净参考、授权补扫、签各补扫片和开赛卡 |
| operator | operator-wangxu-demo | 划补扫片、录试石路径和减速采样 |
| viewer | viewer-wangxu-demo | 核对边界、历史试石评分和开赛卡 |

## 冰务当班

1. 08:40 场务在 B11 记录北端扫片 `LOG-0840`。影响的是沿冰道 1,000–1,250 cm、横向 75–245 cm 的局部。
2. 当值主管登记 16:40 UTC 的开赛轮次和 `GRANITE-R5` 壶组。洁净冰参考包含同道同组 8 条轨迹。
3. 场务在 `POST /draws/{code}/patches` 录影响边界，补扫片首尾须留下 50 cm 的接近和滑出余量，重叠补扫片不能重复登记。
4. 带传感器的 `STONE-1` 从纵向 920 cm 滑至 1,350 cm。它在横向 110 cm 经过左半。路径经过后顺接 10 Hz 的局部速度序列。
5. worker 用限制 ±3 采样点相位差的动态时间规整（DTW）比较速度和相邻速度差。开赛前的掉速突变使第一次试滑失败。场务重新扫片，由主管按 `LOG-REPAIR` 开下一轮。第一次保留在案。
6. 同轮将 `STONE-1` 从左半、`STONE-2` 从右半重滑，两条轨迹均通过才能验收扫片。重复使用同一只石不能充当双侧证据。
7. 主管在 `POST /draws/{code}/start-card` 签开赛卡。赛次下所有登记扫片须先通过，签毕冻结证据。裁判凭 `GET /draws/{code}/start-card` 取签署号。

参考只同赛道同壶组比较，至少四条尺寸相近的轨迹。DTW 使用 0.30 m/s 速度差和 0.12 m/s 每采样间隔速度下降量作相对尺度。参考间留一最近邻距离中位数乘 2.8，设 0.24 的下限，得到样本化判准。接口返回最近参考、距离、阈值和样本摘要。阈值属于模拟场景。

## 交叠上报与取证规则更新（北端复勘剧本）

`050_evidence_reconciliation.sql` 把“两笔上报同一段冰、边角与原片重叠”的裁决落到底册：

- `POST /draws/{code}/patch-reports`（operator/admin）登记场务原始上报到 `patch_reports`。上报是主张，不做重叠拒绝；两名场务可并发提交，赛次行锁保证落账串行且各留时间戳。
- `POST /evidence-rules`（admin）登记取证规则版本（种子含 `R1`）；`POST /draws/{code}/evidence-rule`（admin）为赛次启用规则并执行效力政策：`active` 补丁边界未动的比对按新规则追认有效，`superseded/withdrawn` 旧边界上的比对一律置 `evidence_validity=invalidated`（即使 `throw_comparisons.passed=true`）。
- `POST /draws/{code}/reconcile`（admin）提交若干上报与唯一 `merged_patch_ref`：纯几何规划（`domain/reconciliation.py:plan_reconciliation`）计算上报间交叠、合并外接边界、与在册片的交叠；被合并边界完整包含的旧片标记 `superseded` 并失效其全部证据；仅部分相交则 409，要求显式裁剪。交叠范围只由合并后的唯一冰面承载一套证据。
- `GET /draws/{code}/certification-report` 返回每块冰面、每轮每条试滑的 DTW 结果与证据效力、上报台账、复勘交叠台账和九项验收检查。
- `POST /draws/{code}/start-card` 只统计 `status='active'` 且当前轮左右两侧均有 `passed=true` 且证据有效的补丁，`accepted_patches` 等于在册冰面数；签毕赛次冻结。

一键复现完整剧本（含原片失败-补扫-放行、两笔并发上报、R2 更新、合并片一次掉速失误+唯一补扫+双侧通过、签卡与产物）：

```sh
# 已按上面的 docker compose 起栈并 seed 后，在 backend 容器内：
docker compose exec -T -e BASE_URL=http://127.0.0.1:8000 backend \
  python -m scripts.run_bingwu_scenario
# 本地裸跑（按 .env 配置 DATABASE_URL/REDIS_URL/PROJECT_ID/JWT_SECRET，
# 另起 uvicorn main:app --port 18600 与 python -m core.queue_worker）：
cd backend && python -m scripts.run_bingwu_scenario
```

剧本固定使用赛次 `DRAW-B11-1640`、卡号 `CARD-B11-1640`，产物写入 `artifacts/bingwu-start-card.{json,md}`（容器内为 `/app/artifacts`，可用 `ARTIFACT_DIR` 覆盖）。纯逻辑测试：`cd backend && python -m pytest tests/ -q`。

Python 3.11/FastAPI 处理 API，PostgreSQL 16 保存业务和任务，Redis 保存健康心跳，Nginx 提供反代，worker 计算轨迹相似度。业务在 `backend/domain`，表约束在 `backend/migrations`，启动种子在 `backend/scripts/seed_demo.py`。本地开发使用 `pip install -r backend/requirements.txt`，配置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 后，从 `backend` 启动 `uvicorn main:app` 和 `python -m core.queue_worker`。角色定义见 `001_core.sql` 和路由权限依赖。左右侧由 `patch_geometry.py` 派生、在 `030_stone_throws.sql` 约束。赛次状态在 `010_ice_schedule.sql` 与 `draw_certification.py`。许可证见 [LICENSE](LICENSE)。

## 目录结构

```text
├── backend/                       FastAPI 应用、业务处理和后台任务
│   ├── main.py                    应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile                 构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt           Python 依赖清单
│   ├── core/                      运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py              读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py         登录和身份查询接口
│   │   ├── jobs.py                后台任务入队与状态查询
│   │   └── queue_worker.py        从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/                    冰壶赛道、补扫范围、试石轨迹和裁判签认
│   │   ├── routes.py              业务 API 的路由入口
│   │   ├── patch_geometry.py      计算扫冰片区的坐标与范围
│   │   ├── trajectory_dtw.py      用动态时间规整比较试滑轨迹
│   │   ├── repair_release.py      处理补扫后的复勘放行
│   │   ├── draw_certification.py  保存开赛轮次的裁判认证
│   │   ├── evidence_rules.py      取证规则版本、规则启用与证据效力政策
│   │   ├── patch_reports.py       场务交叠上报底账（并发受理）
│   │   ├── reconciliation.py      交叠几何规划与合并复勘裁决
│   │   ├── evidence_routes.py     规则、上报、复勘与证据说明路由
│   │   ├── tasks.py               为 worker 注册本项目的异步任务
│   │   └── seed.py                准备业务演示数据
│   ├── migrations/                按编号执行的 PostgreSQL 迁移，覆盖赛道赛程、扫冰范围、试石与开赛凭据
│   │   ├── 001_core.sql           创建账号、审计事件和任务队列表
│   │   └── 050_evidence_reconciliation.sql  取证规则、上报底账、复勘台账与证据效力
│   ├── scripts/                   演示环境初始化命令
│   │   ├── seed_demo.py           初始化演示账号并导入业务样例
│   │   └── run_bingwu_scenario.py 北端交叠上报+规则更新+签卡的一键剧本
│   └── tests/                     交叠几何与 DTW 判准纯逻辑测试
├── gateway/                       Nginx 网关配置
│   └── default.conf               转发 HTTP 请求到 API，并限制登录频率
├── .env.example                   本地启动所需的环境变量示例
└── docker-compose.yml             编排网关、API、worker、PostgreSQL 与 Redis
```
