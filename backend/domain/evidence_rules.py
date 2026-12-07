"""Evidence rule catalog, draw-level rule activation and evidence validity policy.

R2（边界绑定取证规则）的执行口径：

* 规则更新只改变“证据在当前边界下是否有效”，不重算 DTW 距离；
* 属于 active 补丁、边界未动的比对，按新规则追认有效，保留原证据；
* 属于 superseded/withdrawn 补丁（旧边界已被复勘取代）的比对，
  即使 ``throw_comparisons.passed=true`` 也裁定失效。
"""
import json

from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import sheets


class EvidenceRuleCreate(BaseModel):
    rule_version: str = Field(pattern=r"^R[0-9]{1,3}(-[A-Z0-9-]{1,20})?$", min_length=2, max_length=24)
    title: str = Field(min_length=2, max_length=120)
    policy: str = Field(default="", max_length=2000)


class DrawRuleActivation(BaseModel):
    rule_version: str = Field(pattern=r"^R[0-9]{1,3}(-[A-Z0-9-]{1,20})?$", min_length=2, max_length=24)


def register_rule(conn, data: EvidenceRuleCreate, actor: str) -> dict:
    exists = conn.execute("SELECT rule_version FROM evidence_rules WHERE rule_version=%s",
                          (data.rule_version,)).fetchone()
    if exists:
        raise DomainError(409, f"Evidence rule {data.rule_version} already registered")
    return conn.execute(
        "INSERT INTO evidence_rules(rule_version,title,policy,created_by) VALUES (%s,%s,%s,%s) "
        "RETURNING *",
        (data.rule_version, data.title, data.policy, actor),
    ).fetchone()


def list_rules(conn):
    return conn.execute(
        "SELECT rule_version,title,policy,effective_at,created_by FROM evidence_rules ORDER BY effective_at",
    ).fetchall()


def apply_draw_rule(conn, draw, rule_version: str, actor: str | None) -> dict:
    rule = conn.execute("SELECT * FROM evidence_rules WHERE rule_version=%s", (rule_version,)).fetchone()
    if rule is None:
        raise DomainError(404, f"Evidence rule {rule_version} is not registered")

    conn.execute("UPDATE draw_sessions SET active_rule=%s WHERE code=%s",
                 (rule_version, draw["code"]))

    # 为所有已有比对补齐效力行（新比对由 worker 直接写入）。
    conn.execute(
        "INSERT INTO evidence_validity(throw_tag,rule_version,valid,status,reason,decided_by) "
        "SELECT c.throw_tag, %s, true, 'valid', 'Evidence produced under the active rule', %s "
        "FROM throw_comparisons c JOIN clearance_throws t ON t.tag=c.throw_tag "
        "WHERE t.draw_code=%s "
        "ON CONFLICT (throw_tag) DO NOTHING",
        (rule_version, actor, draw["code"]),
    )

    retained: list[str] = []
    invalidated: list[str] = []

    # 未动区域（active 补丁）：原证据按新规则追认。
    active_tags = [r["throw_tag"] for r in conn.execute(
        "SELECT v.throw_tag AS throw_tag FROM evidence_validity v "
        "JOIN clearance_throws t ON t.tag=v.throw_tag "
        "JOIN repair_patches p ON p.draw_code=t.draw_code AND p.patch_ref=t.patch_ref "
        "WHERE t.draw_code=%s AND p.status='active'",
        (draw["code"],),
    ).fetchall()]
    for tag in active_tags:
        conn.execute(
            "UPDATE evidence_validity SET rule_version=%s, valid=true, status='valid', "
            "reason='Boundary unchanged; original current-round evidence retained under the updated rule', "
            "decided_at=now(), decided_by=%s WHERE throw_tag=%s",
            (rule_version, actor, tag),
        )
        retained.append(tag)

    # 旧边界（superseded/withdrawn 补丁）：其上的通过一律失效。
    stale = conn.execute(
        "SELECT v.throw_tag AS throw_tag, p.patch_ref AS patch_ref, p.status AS patch_status "
        "FROM evidence_validity v "
        "JOIN clearance_throws t ON t.tag=v.throw_tag "
        "JOIN repair_patches p ON p.draw_code=t.draw_code AND p.patch_ref=t.patch_ref "
        "WHERE t.draw_code=%s AND p.status<>'active'",
        (draw["code"],),
    ).fetchall()
    for row in stale:
        conn.execute(
            "UPDATE evidence_validity SET rule_version=%s, valid=false, status='invalidated', "
            "reason=%s, decided_at=now(), decided_by=%s WHERE throw_tag=%s",
            (rule_version,
             f"Pass on old boundary {row['patch_ref']} ({row['patch_status']}) is void after "
             f"the evidence rule update to {rule_version}",
             actor, row["throw_tag"]),
        )
        invalidated.append(row["throw_tag"])

    return {"draw_code": draw["code"], "active_rule": rule_version,
            "retained_tags": sorted(set(retained)), "invalidated_tags": sorted(set(invalidated))}


def certification_report(conn, code: str) -> dict:
    draw = sheets.get_draw(conn, code)
    card = conn.execute("SELECT * FROM draw_start_cards WHERE draw_code=%s", (code,)).fetchone()
    patches = conn.execute(
        "SELECT * FROM repair_patches WHERE draw_code=%s ORDER BY patch_ref", (code,),
    ).fetchall()

    surfaces = []
    for patch in patches:
        throws = conn.execute(
            "SELECT t.tag,t.round_number,t.stone_id,t.side,t.lane_cm,t.from_cm,t.to_cm,"
            "c.best_reference,c.distance,c.pass_limit,c.passed,c.samples,c.training_digest,"
            "v.rule_version AS validity_rule,v.valid AS evidence_valid,v.status AS validity_status,v.reason AS validity_reason "
            "FROM clearance_throws t "
            "LEFT JOIN throw_comparisons c ON c.throw_tag=t.tag "
            "LEFT JOIN evidence_validity v ON v.throw_tag=t.tag "
            "WHERE t.draw_code=%s AND t.patch_ref=%s ORDER BY t.round_number,t.side,t.tag",
            (code, patch["patch_ref"]),
        ).fetchall()
        current = [t for t in throws if t["round_number"] == patch["current_round"]]
        current_valid_sides = sorted({
            t["side"] for t in current
            if t["passed"] is True and t["evidence_valid"] is not False
        })
        surfaces.append({
            "patch_ref": patch["patch_ref"],
            "status": patch["status"],
            "boundary_revision": patch["boundary_revision"],
            "evidence_rule": patch["evidence_rule"],
            "superseded_by": patch["superseded_by"],
            "accepted_by": patch["accepted_by"],
            "current_round": patch["current_round"],
            "geometry": {
                "from_cm": patch["from_cm"], "to_cm": patch["to_cm"],
                "left_cm": patch["left_cm"], "right_cm": patch["right_cm"],
            },
            "current_round_valid_sides": current_valid_sides,
            "current_round_complete": current_valid_sides == ["left", "right"],
            "throws": [dict(t) for t in throws],
        })

    reports = [dict(r) for r in conn.execute(
        "SELECT report_ref,reporter,from_cm,to_cm,left_cm,right_cm,sweep_log,submitted_at,status,resolution "
        "FROM patch_reports WHERE draw_code=%s ORDER BY submitted_at,id", (code,),
    ).fetchall()]
    reconciliations = []
    for row in conn.execute(
        "SELECT * FROM patch_reconciliations WHERE draw_code=%s ORDER BY id", (code,),
    ).fetchall():
        item = dict(row)
        for key in ("report_refs", "geometry", "overlap_map", "invalidated_tags"):
            if isinstance(item.get(key), str):
                item[key] = json.loads(item[key])
        reconciliations.append(item)

    active_geometries = [
        {"patch_ref": p["patch_ref"],
         "rect": (p["from_cm"], p["to_cm"], p["left_cm"], p["right_cm"])}
        for p in patches if p["status"] == "active"
    ]
    from domain.reconciliation import intersects
    active_overlaps = []
    for i, a in enumerate(active_geometries):
        for b in active_geometries[i + 1:]:
            if intersects(a["rect"], b["rect"]):
                active_overlaps.append({"patches": [a["patch_ref"], b["patch_ref"]]})

    active_refs = {s["patch_ref"] for s in surfaces if s["status"] == "active"}
    single_owner = bool(reconciliations) and all(
        rec["merged_patch_ref"] in active_refs
        and all(
            overlap.get("evidence_owner") == "merged_patch"
            for overlap in rec.get("overlap_map", {}).get("report_overlaps", [])
        )
        for rec in reconciliations
    )
    return {
        "draw": dict(draw),
        "active_rule": draw["active_rule"],
        "card": dict(card) if card else None,
        "surfaces": surfaces,
        "field_reports": reports,
        "reconciliations": reconciliations,
        "active_patch_overlaps": active_overlaps,
        "checks": {
            "every_active_surface_has_current_left_and_right": all(
                s["status"] != "active" or s["current_round_complete"] for s in surfaces
            ) and bool(active_refs),
            "no_overlap_between_active_surfaces": not active_overlaps,
            "overlap_evidence_single_owner": single_owner,
            "start_card_issued": card is not None,
        },
    }
