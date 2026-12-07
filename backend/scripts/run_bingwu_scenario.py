"""端到端复勘剧本：北端扫片放行 -> 两笔交叠上报 -> 取证规则更新 ->
交叠合并去重 -> 一次补扫与四投额度内的双侧试滑 -> 签出开赛卡 -> 出证据说明。

用法（本地直连 uvicorn）：
    cd backend
    DATABASE_URL=... REDIS_URL=... PROJECT_ID=wangxu-0021 JWT_SECRET=... \
        python -m scripts.run_bingwu_scenario

容器/compose 内可设 BASE_URL=http://127.0.0.1:8000 执行同一剧本。
脚本只通过 HTTP API 操作，worker 负责 DTW 比对；产物写入 /workspace/artifacts
（可用 ARTIFACT_DIR 覆盖）。重复运行且开赛卡已存在时，只重建证据说明产物。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.trajectory_dtw import compare  # noqa: E402

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:18600").rstrip("/")


def _default_artifact_dir() -> Path:
    env_dir = os.environ.get("ARTIFACT_DIR")
    if env_dir:
        return Path(env_dir)
    # Agent 容器里 /workspace 是可写共享工作区；compose 后端容器内没有 /workspace，
    # 回退到当前工作目录下的 artifacts（镜像 WORKDIR /app 归 app 用户可写）。
    if os.path.isdir("/workspace") and os.access("/workspace", os.W_OK):
        return Path("/workspace/artifacts")
    return Path("artifacts")


ARTIFACT_DIR = _default_artifact_dir()
PASSWORDS = {
    "admin": os.environ.get("DEMO_ADMIN_PASSWORD", "admin-wangxu-demo"),
    "operator": os.environ.get("DEMO_OPERATOR_PASSWORD", "operator-wangxu-demo"),
    "viewer": os.environ.get("DEMO_VIEWER_PASSWORD", "viewer-wangxu-demo"),
}

DRAW_CODE = "DRAW-B11-1640"
SHEET = "ICE-B11"
STONE_SET = "GRANITE-R5"
STARTS_AT = "2026-12-07T16:40:00+00:00"
CARD_REF = "CARD-B11-1640"
RULE_R2 = "R2"

# 已放行的北段原片（README 口径）：纵向 1000-1250，横向 75-245。
O_PATCH = "P-LOG-0840"
O_GEO = dict(from_cm=1000, to_cm=1250, left_cm=75, right_cm=245)
# 更早的未动区域：赛道中段一片已验收扫片，规则更新后沿用原证据。
U_PATCH = "P-LOG-0839"
U_GEO = dict(from_cm=2000, to_cm=2240, left_cm=100, right_cm=260)
# 两名场务对同一段新冰的两笔上报：互相交叠，且边角压在原片上。
REPORT_A = dict(report_ref="RPT-A", from_cm=1180, to_cm=1480, left_cm=75, right_cm=245,
                sweep_log="LOG-RPT-A", reporter="operator")
REPORT_B = dict(report_ref="RPT-B", from_cm=980, to_cm=1260, left_cm=70, right_cm=250,
                sweep_log="LOG-RPT-B", reporter="operator")
# 复勘合并后的唯一新冰面（外接边界），完整包含旧北段边界。
M_PATCH = "P-NORTH-R2"
M_GEO = dict(from_cm=980, to_cm=1480, left_cm=70, right_cm=250)

BAD_DROP = [2.90, 2.73, 2.57, 2.40, 2.25, 1.45, 0.92, 0.80, 0.72, 0.66, 0.60, 0.55]
BASE_TRACE = [2.90, 2.73, 2.57, 2.40, 2.25, 2.09, 1.94, 1.79, 1.66, 1.52, 1.40, 1.29]

TIMELINE: list[dict] = []


def log(step: str, detail: str = "") -> None:
    entry = {"at": datetime.now(timezone.utc).isoformat(), "step": step, "detail": detail}
    TIMELINE.append(entry)
    print(f"[{entry['at'][11:19]}] {step} {detail}")


class Api:
    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}

    def login(self, role: str) -> str:
        body = json.dumps({"username": role, "password": PASSWORDS[role]}).encode()
        _, data = self.request("POST", "/auth/login", body=body,
                               headers={"Content-Type": "application/json"})
        self.tokens[role] = data["access_token"]
        return self.tokens[role]

    def request(self, method: str, path: str, token: str | None = None,
                body: dict | bytes | None = None, headers: dict | None = None,
                expected: tuple[int, ...] = (200, 201, 202)) -> tuple[int, dict]:
        url = BASE_URL + path
        data = None
        hdrs = dict(headers or {})
        if isinstance(body, dict):
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode()
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            status = exc.code
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {"detail": raw}
            if status not in expected:
                raise AssertionError(f"{method} {path} -> {status}: {payload}") from None
            return status, payload
        payload = json.loads(raw) if raw else {}
        if status not in expected:
            raise AssertionError(f"{method} {path} -> {status}: {payload}")
        return status, payload

    def get(self, path: str, role: str = "viewer") -> dict:
        _, data = self.request("GET", path, token=self.tokens[role])
        return data

    def post(self, path: str, body: dict, role: str = "operator",
             expected: tuple[int, ...] = (200, 201, 202)) -> dict:
        _, data = self.request("POST", path, token=self.tokens[role], body=body, expected=expected)
        return data

    def wait_job(self, job_id: int, timeout: float = 40.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get(f"/jobs/{job_id}", role="operator")
            if job["status"] in ("succeeded", "failed"):
                if job["status"] == "failed":
                    raise AssertionError(f"job {job_id} failed: {job.get('error')}")
                return job
            time.sleep(0.25)
        raise TimeoutError(f"job {job_id} did not finish")

    def throw_and_wait(self, patch: str, throw: dict) -> dict:
        resp = self.post(f"/draws/{DRAW_CODE}/patches/{patch}/throws", throw, role="operator")
        job = self.wait_job(resp["job"]["id"])
        rows = self.get(f"/draws/{DRAW_CODE}/patches/{patch}/throws", role="operator")["throws"]
        match = [r for r in rows if r["tag"] == throw["tag"]]
        if not match:
            raise AssertionError(f"throw {throw['tag']} missing after job {job['id']}")
        return match[0]


def passing_trace(refs: list[dict], salt: int) -> list[float]:
    """Build a stone trace that the same DTW rule accepts; verify locally first."""
    candidates = []
    for amp in (0.002, 0.004, 0.008, 0.012):
        candidates.append([round(v + (amp if (j + salt) % 2 else -amp), 3)
                           for j, v in enumerate(BASE_TRACE)])
    candidates.append(list(refs[salt % len(refs)]["speed_ms"]))
    for trace in candidates:
        verdict = compare(trace, refs)
        if verdict["passed"] and verdict["distance"] <= 0.15:
            return trace
    return list(refs[0]["speed_ms"])


def build_mark(patch_ref: str, geo: dict, sweep_log: str) -> dict:
    return {"patch_ref": patch_ref, "sweep_log": sweep_log, **geo}


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    api = Api()
    api.login("admin")
    api.login("operator")
    api.login("viewer")
    log("login", "admin/operator/viewer 均取得 Bearer token")

    # 幂等：开赛卡已存在则只重建说明产物。
    card_resp = api.request("GET", f"/draws/{DRAW_CODE}/start-card", token=api.tokens["viewer"],
                            expected=(200, 404))[1]
    if isinstance(card_resp, dict) and card_resp.get("card_ref") == CARD_REF:
        report = api.get(f"/draws/{DRAW_CODE}/certification-report", role="viewer")
        write_artifacts(report, reused=True)
        print("开赛卡已存在，已重建证据说明产物：", CARD_REF)
        return 0

    # 1) 赛次与洁净参考（种子已导入 ICE-B11 / GRANITE-R5 的 8 条轨迹）。
    api.post("/draws", {"code": DRAW_CODE, "sheet": SHEET, "stone_set": STONE_SET,
                        "starts_at": STARTS_AT}, role="admin")
    log("schedule draw", f"{DRAW_CODE} @ {SHEET} / {STONE_SET} / {STARTS_AT}")
    refs = api.get(f"/draws/{DRAW_CODE}/references", role="operator")["reference_throws"]
    if len([r for r in refs if abs(len(r["speed_ms"]) - 12) <= 3]) < 4:
        raise AssertionError("需要至少四条尺寸相近的洁净参考轨迹")
    log("clean references", f"{len(refs)} 条，同赛道同壶组")

    # 2) 未动区域 P-LOG-0839：首轮左右两侧一次通过并验收（原证据，R1）。
    api.post(f"/draws/{DRAW_CODE}/patches", build_mark(U_PATCH, U_GEO, "LOG-0839"), role="operator")
    log("mark untouched patch", U_PATCH)
    u_l = api.throw_and_wait(U_PATCH, {
        "tag": "TH-0839-R1-L", "stone_id": "STONE-5", "lane_cm": 150,
        "from_cm": 1920, "to_cm": 2320, "speed_ms": passing_trace(refs, 5)})
    u_r = api.throw_and_wait(U_PATCH, {
        "tag": "TH-0839-R1-R", "stone_id": "STONE-6", "lane_cm": 220,
        "from_cm": 1920, "to_cm": 2320, "speed_ms": passing_trace(refs, 6)})
    assert u_l["passed"] is True and u_r["passed"] is True, (u_l, u_r)
    api.post(f"/draws/{DRAW_CODE}/patches/{U_PATCH}/accept", {}, role="admin")
    log("accept untouched patch", f"L d={u_l['distance']} / R d={u_r['distance']} 均通过")

    # 3) 北端原片 P-LOG-0840：第一次左滑掉速突变失败 -> LOG-REPAIR 开第二轮 ->
    #    同轮 STONE-1 左、STONE-2 右均通过 -> 主管验收（“北端扫片已放行”）。
    api.post(f"/draws/{DRAW_CODE}/patches", build_mark(O_PATCH, O_GEO, "LOG-0840"), role="operator")
    log("mark north patch", O_PATCH)
    o_bad = api.throw_and_wait(O_PATCH, {
        "tag": "TH-0840-R1-L", "stone_id": "STONE-1", "lane_cm": 110,
        "from_cm": 920, "to_cm": 1350, "speed_ms": BAD_DROP})
    assert o_bad["passed"] is False, f"expected first throw to fail: {o_bad}"
    log("north first throw failed",
        f"{o_bad['tag']} distance={o_bad['distance']} > limit={o_bad['pass_limit']}（记录保留在案）")
    retest = api.post(f"/draws/{DRAW_CODE}/patches/{O_PATCH}/resweep",
                      {"repair_log": "LOG-REPAIR-0840"}, role="admin")
    assert retest["round_number"] == 2
    log("authorize resweep", "LOG-REPAIR-0840 -> round 2")
    o_l = api.throw_and_wait(O_PATCH, {
        "tag": "TH-0840-R2-L", "stone_id": "STONE-1", "lane_cm": 110,
        "from_cm": 920, "to_cm": 1350, "speed_ms": passing_trace(refs, 1)})
    o_r = api.throw_and_wait(O_PATCH, {
        "tag": "TH-0840-R2-R", "stone_id": "STONE-2", "lane_cm": 210,
        "from_cm": 920, "to_cm": 1350, "speed_ms": passing_trace(refs, 2)})
    assert o_l["passed"] is True and o_r["passed"] is True, (o_l, o_r)
    api.post(f"/draws/{DRAW_CODE}/patches/{O_PATCH}/accept", {}, role="admin")
    log("north patch released", "round-2 左右双侧通过并验收（R1 原证据）")

    # 4) 取证规则更新：登记 R2（边界绑定 + 交叠单证据 + 旧边界失效）。
    api.post("/evidence-rules", {
        "rule_version": RULE_R2,
        "title": "边界绑定取证与交叠去重规则",
        "policy": "证据绑定采证边界版本；两笔以上同段上报复勘合并为唯一冰面，交叠只留一套证据；"
                  "规则更新后被新边界取代的旧边界通过失效，边界未动区域追认原证据。",
    }, role="admin")
    log("evidence rule updated", f"{RULE_R2} 已登记")

    # 5) 两名场务同时提交两笔交叠上报（并发 HTTP，服务端赛次行锁串行落账）。
    def submit(report: dict) -> dict:
        return api.post(f"/draws/{DRAW_CODE}/patch-reports", report, role="operator")

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(submit, REPORT_A)
        fut_b = pool.submit(submit, REPORT_B)
        rep_a, rep_b = fut_a.result(), fut_b.result()
    elapsed = time.monotonic() - t0
    log("two reports submitted concurrently",
        f"RPT-A id={rep_a['id']} @ {rep_a['submitted_at']} / RPT-B id={rep_b['id']} @ {rep_b['submitted_at']} "
        f"client wall={elapsed:.3f}s")
    assert rep_a["report_ref"] == "RPT-A" and rep_b["report_ref"] == "RPT-B"

    # 6) 主管复勘裁决：两笔合并为 P-NORTH-R2；其边界完整包含旧北段 P-LOG-0840，
    #    旧边界证据按 R2 失效；与未动片 P-LOG-0839 不相交。
    recon = api.post(f"/draws/{DRAW_CODE}/reconcile", {
        "report_refs": ["RPT-A", "RPT-B"],
        "merged_patch_ref": M_PATCH,
        "rule_version": RULE_R2,
        "note": "两笔上报为同一段新冰的重复边角主张，外接合并为唯一冰面；压在原片上的交叠随旧边界一并被新边界取代",
    }, role="admin")
    log("reconcile overlap reports",
        f"merged={M_PATCH} geo={recon['plan']['merged_geometry']} "
        f"report_overlaps={len(recon['plan']['report_overlaps'])} "
        f"superseded={[p['patch_ref'] for p in recon['plan']['superseded_patches']]} "
        f"invalidated_tags={recon['invalidated_tags']}")
    assert [p["patch_ref"] for p in recon["plan"]["superseded_patches"]] == [O_PATCH]
    # 旧边界 P-LOG-0840 上的全部采证（含第一轮失败留档与第二轮左右通过）随边界取代而失效。
    assert set(recon["invalidated_tags"]) == {
        "TH-0840-R1-L", "TH-0840-R2-L", "TH-0840-R2-R"}
    assert len(recon["plan"]["report_overlaps"]) == 1

    # 7) 赛次启用 R2：未动片 U 的原证据被追认保留；旧北段证据维持失效。
    activation = api.post(f"/draws/{DRAW_CODE}/evidence-rule",
                          {"rule_version": RULE_R2}, role="admin")
    log("activate R2 for draw",
        f"retained={activation['retained_tags']} invalidated={activation['invalidated_tags']}")
    assert set(activation["retained_tags"]) == {"TH-0839-R1-L", "TH-0839-R1-R"}
    assert {"TH-0840-R2-L", "TH-0840-R2-R"} <= set(activation["invalidated_tags"])

    # 8) 合并新冰面的当前轮试滑：先有一次左侧掉速失误（裁判担心的“一块失误”），
    #    用掉仅剩的一次补扫 LOG-REPAIR-R2；第二轮 STONE-3 左、STONE-4 右均通过。
    m_bad = api.throw_and_wait(M_PATCH, {
        "tag": "TH-R2-R1-L", "stone_id": "STONE-3", "lane_cm": 110,
        "from_cm": 900, "to_cm": 1560, "speed_ms": BAD_DROP})
    assert m_bad["passed"] is False
    log("merged patch first left throw failed",
        f"{m_bad['tag']} d={m_bad['distance']}>{m_bad['pass_limit']}；额度内保留失败记录")
    retest_m = api.post(f"/draws/{DRAW_CODE}/patches/{M_PATCH}/resweep",
                        {"repair_log": "LOG-REPAIR-R2"}, role="admin")
    assert retest_m["round_number"] == 2
    log("authorize the only remaining resweep", "LOG-REPAIR-R2 -> round 2")
    m_l = api.throw_and_wait(M_PATCH, {
        "tag": "TH-R2-R2-L", "stone_id": "STONE-3", "lane_cm": 110,
        "from_cm": 900, "to_cm": 1560, "speed_ms": passing_trace(refs, 3)})
    m_r = api.throw_and_wait(M_PATCH, {
        "tag": "TH-R2-R2-R", "stone_id": "STONE-4", "lane_cm": 210,
        "from_cm": 900, "to_cm": 1560, "speed_ms": passing_trace(refs, 4)})
    assert m_l["passed"] is True and m_r["passed"] is True and m_l["evidence_valid"] is not False
    api.post(f"/draws/{DRAW_CODE}/patches/{M_PATCH}/accept", {}, role="admin")
    log("merged patch accepted", f"round-2 L d={m_l['distance']} / R d={m_r['distance']} 双通过且证据有效")

    # 9) 主管签出开赛卡；签毕赛次冻结。裁判角色凭 GET 取签署号。
    card = api.post(f"/draws/{DRAW_CODE}/start-card", {"card_ref": CARD_REF}, role="admin")
    log("start card issued", f"card_ref={card['card_ref']} accepted_patches={card['accepted_patches']} "
                             f"certified_by={card['certified_by']}")
    viewer_card = api.get(f"/draws/{DRAW_CODE}/start-card", role="viewer")
    assert viewer_card["card_ref"] == CARD_REF

    report = api.get(f"/draws/{DRAW_CODE}/certification-report", role="viewer")
    checks = evaluate(report)
    for name, ok in checks.items():
        print(f"CHECK {'PASS' if ok else 'FAIL'}: {name}")
    if not all(checks.values()):
        write_artifacts(report, checks=checks)
        raise AssertionError(f"evidence checks failed: {checks}")
    write_artifacts(report, checks=checks, card=card)
    print("\n开赛卡已签出：", CARD_REF)
    print("最终在册冰面：", [s["patch_ref"] for s in report["surfaces"] if s["status"] == "active"])
    return 0


def evaluate(report: dict) -> dict:
    active = [s for s in report["surfaces"] if s["status"] == "active"]
    superseded = [s for s in report["surfaces"] if s["status"] == "superseded"]
    checks = {}
    checks["至少两块在册冰面（未动片 + 合并片）"] = len(active) == 2
    checks["每块在册冰面当前轮均有左右有效通过"] = all(s["current_round_complete"] for s in active)
    checks["在册冰面几何互不交叠"] = report["checks"]["no_overlap_between_active_surfaces"]
    checks["两笔上报均已合并落账"] = {r["report_ref"]: r["status"] for r in report["field_reports"]} == \
        {"RPT-A": "merged", "RPT-B": "merged"}
    recon = report["reconciliations"][-1]
    checks["上报间交叠只登记一个合并证据主体"] = len(recon["overlap_map"]["report_overlaps"]) == 1 \
        and recon["merged_patch_ref"] == M_PATCH
    old = next(s for s in superseded if s["patch_ref"] == O_PATCH)
    old_valid = {t["tag"]: t["evidence_valid"] for t in old["throws"]
                 if t["round_number"] == 2 and t["side"] in ("left", "right")}
    checks["旧边界 P-LOG-0840 的 R2 左右通过已失效"] = \
        old_valid == {"TH-0840-R2-L": False, "TH-0840-R2-R": False}
    untouched = next(s for s in report["surfaces"] if s["patch_ref"] == U_PATCH)
    kept = {t["tag"]: (t["passed"], t["evidence_valid"], t["validity_rule"])
            for t in untouched["throws"] if t["round_number"] == 1}
    checks["未动区域 P-LOG-0839 沿用原证据且 R2 追认有效"] = all(
        p is True and v is True and rule == RULE_R2 for p, v, rule in kept.values()) and len(kept) == 2
    checks["开赛卡存在且计数为在册冰面数"] = bool(report["card"]) and report["card"]["accepted_patches"] == len(active)
    checks["赛次已冻结为 certified"] = report["draw"]["phase"] == "certified"
    return checks


def write_artifacts(report: dict, checks: dict | None = None, reused: bool = False,
                    card: dict | None = None) -> None:
    checks = checks or report.get("checks", {})
    payload = {
        "scenario": "北端扫片交叠上报与取证规则更新",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE_URL,
        "reused_existing_card": reused,
        "draw_code": DRAW_CODE,
        "card": report.get("card") or card,
        "checks": checks,
        "timeline": TIMELINE,
        "report": report,
        "resource_accounting": {
            "remaining_before_new_reports": {"resweep_authorizations": 1, "throws": 4},
            "naive_two_reports_two_patches_required_passing_throws": 4,
            "reconciled_single_patch_required_passing_throws": 2,
            "throws_saved_by_merging": 2,
            "actual_throws_on_merged_patch": 3,
            "actual_breakdown": ["R2-R1-L failed (sudden deceleration, retained)",
                                 "R2-R2-L passed", "R2-R2-R passed"],
            "resweeps_used": 1,
            "resweep_logs": ["LOG-REPAIR-0840 (north original episode)", "LOG-REPAIR-R2 (merged patch)"],
            "note": "原片 P-LOG-0840 的失败-补扫-通过发生在‘已放行’阶段；新交叠段预算内"
                    "仅再用一次补扫。合并把两笔上报的双侧证据需求从 4 投降为 2 个合格投，省两投。",
        },
    }
    (ARTIFACT_DIR / "bingwu-start-card.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (ARTIFACT_DIR / "bingwu-start-card.md").write_text(render_markdown(payload), encoding="utf-8")
    print(f"artifacts written: {ARTIFACT_DIR / 'bingwu-start-card.md'}")


def render_markdown(payload: dict) -> str:
    report = payload["report"]
    card = payload["card"] or {}
    lines = [
        "# 开赛卡签出说明 · 清道冰壶场 B11 北端复勘",
        "",
        f"- 生成时间（UTC）：{payload['generated_at']}",
        f"- 赛次：`{payload['draw_code']}`（{report['draw']['sheet']} / "
        f"{report['draw']['stone_set']} / starts {report['draw']['starts_at']}）",
        f"- 当前取证规则：**{report['active_rule']}**；赛次状态：`{report['draw']['phase']}`",
        f"- 开赛卡签署号：**`{card.get('card_ref', CARD_REF)}`**；"
        f"计入在册冰面 **{card.get('accepted_patches', '?')}** 块；签署人：`{card.get('certified_by', 'admin')}`",
        "",
        "## 验收结论",
        "",
    ]
    for name, ok in payload["checks"].items():
        if isinstance(ok, bool):
            lines.append(f"- {'✅ PASS' if ok else '❌ FAIL'}：{name}")
    lines += [
        "",
        "## 最终每块冰面的当前轮左右两侧试滑",
        "",
        "| 冰面 | 状态 | 边界(纵cm/横cm) | 当前轮 | 左侧证据 | 右侧证据 | 效力 |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in report["surfaces"]:
        geo = f"{s['geometry']['from_cm']}-{s['geometry']['to_cm']} / {s['geometry']['left_cm']}-{s['geometry']['right_cm']}"

        def side_cell(side: str) -> str:
            rows = [t for t in s["throws"] if t["round_number"] == s["current_round"] and t["side"] == side]
            if not rows:
                return "—"
            t = rows[-1]
            verdict = "通过" if t["passed"] is True else ("未通过" if t["passed"] is False else "比对中")
            validity = "有效" if t["evidence_valid"] is True else (
                "失效" if t["evidence_valid"] is False else "无效力记录")
            return (f"`{t['tag']}` {t['stone_id']}@lane{t['lane_cm']} "
                    f"d={t['distance']}≤{t['pass_limit']} {verdict} / {validity}（{t['validity_rule']}）")

        lines.append(f"| `{s['patch_ref']}` | {s['status']}"
                     + (f"→`{s['superseded_by']}`" if s.get("superseded_by") else "")
                     + f" | {geo} | R{s['current_round']} | {side_cell('left')} | {side_cell('right')} | "
                       f"{'双侧齐备' if s['current_round_complete'] else '缺侧'} |")
    lines += [
        "",
        "## 两笔上报与交叠台账（交叠只有一套证据）",
        "",
        "| 上报 | 报告人 | 几何(纵/横) | 状态 | 裁决 |",
        "|---|---|---|---|---|",
    ]
    for r in report["field_reports"]:
        lines.append(
            f"| `{r['report_ref']}` | `{r['reporter']}` | "
            f"{r['from_cm']}-{r['to_cm']} / {r['left_cm']}-{r['right_cm']} | {r['status']} | {r['resolution']} |")
    for rec in report["reconciliations"]:
        lines += [
            "",
            f"复勘裁决 `#{rec['id']}`：合并主体 **`{rec['merged_patch_ref']}`**，规则 `{rec['rule_version']}`",
            f"- 合并几何：`{json.dumps(rec['geometry'], ensure_ascii=False)}`",
            f"- 上报间交叠：{json.dumps(rec['overlap_map']['report_overlaps'], ensure_ascii=False)}",
            f"- 与在册片交叠/取代：{json.dumps(rec['overlap_map']['existing_overlaps'], ensure_ascii=False)}",
            f"- 被失效的旧边界证据：{json.dumps(rec['invalidated_tags'], ensure_ascii=False)}",
            f"- 证据归属原则：{rec['overlap_map']['ownership']}",
        ]
    lines += [
        "",
        "## 取证规则更新的效力",
        "",
        "- **旧边界失效**：`P-LOG-0840`（LOG-0840 原片，边界 1000–1250 / 75–245）被合并边界 "
        "`P-NORTH-R2`（980–1480 / 70–250）完整包含并取代；其第二轮 `TH-0840-R2-L`、`TH-0840-R2-R` "
        "虽 DTW 比对通过，`evidence_validity` 已裁定为 `invalidated`，不计入开赛卡。",
        "- **未动区域沿用原证据**：`P-LOG-0839`（2000–2240 / 100–260）无任何上报触及，"
        "R1 第一轮 `TH-0839-R1-L/R` 的通过在 R2 下追认有效。",
        "- **交叠不产生两套证据**：RPT-A 与 RPT-B 的交叠 [1180–1260 / 75–245] 只由合并片 "
        "`P-NORTH-R2` 的当前轮左右试滑承载；原片与上报的交叠随旧边界整体失效，不存在第二套在册证据。",
        "",
        "## 投次与补扫额度对账",
        "",
        f"- 开赛前剩余：{payload['resource_accounting']['remaining_before_new_reports']['resweep_authorizations']} 次补扫、"
        f"{payload['resource_accounting']['remaining_before_new_reports']['throws']} 投时间。",
        f"- 两笔上报若各自立片：需 {payload['resource_accounting']['naive_two_reports_two_patches_required_passing_throws']} 个合格双侧投。",
        f"- 合并为一块冰面后：仅需 {payload['resource_accounting']['reconciled_single_patch_required_passing_throws']} 个合格投，"
        f"**省 {payload['resource_accounting']['throws_saved_by_merging']} 投**。",
        f"- 合并片实际投 {payload['resource_accounting']['actual_throws_on_merged_patch']} 投："
        + "；".join(payload["resource_accounting"]["actual_breakdown"]) + "。",
        f"- 补扫使用 {payload['resource_accounting']['resweeps_used']} 次（新交叠段 `LOG-REPAIR-R2`），"
        "失败的第一次记录按规保留在案。",
        "",
        "## 操作时间线",
        "",
    ]
    for e in payload["timeline"]:
        lines.append(f"- `{e['at']}` {e['step']} {e['detail']}")
    lines += ["", "---", "完整机器可读证据：`artifacts/bingwu-start-card.json`；"
                    "复勘接口：`GET /draws/{code}/certification-report`。"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print("SCENARIO FAILED:", exc, file=sys.stderr)
        raise
