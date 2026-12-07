"""Overlap-aware reconciliation of duplicate field reports into one ice surface.

两名场务对同一段冰的上报可能边角互相交叠，也可能与已放行的原片交叠。
本模块把“交叠几何裁决”做成纯函数 ``plan_reconciliation``，持久化部分只负责
按裁决落账：

* 选中的上报合并为唯一在册补丁，几何取各上报外接矩形（合并边界）；
* 上报之间的交叠只由合并后的补丁承载一套证据；
* 若某块在册补丁被合并边界完整包含，说明它是被新边界取代的旧边界，
  其证据按当前取证规则失效；
* 与合并边界只是部分相交的在册补丁无法用矩形干净切分，拒绝自动合并，
  交由主管显式裁剪，避免静默产生两套证据。
"""
from typing import Any

from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import patch_geometry, sheets


class ReconcileRequest(BaseModel):
    report_refs: list[sheets.Code] = Field(min_length=1, max_length=10)
    merged_patch_ref: sheets.Code
    rule_version: str = Field(pattern=r"^R[0-9]{1,3}(-[A-Z0-9-]{1,20})?$", min_length=2, max_length=24)
    note: str = Field(default="", max_length=1000)


Rect = tuple[int, int, int, int]  # from_cm, to_cm, left_cm, right_cm


def rect_of(row: dict[str, Any]) -> Rect:
    return (row["from_cm"], row["to_cm"], row["left_cm"], row["right_cm"])


def intersects(a: Rect, b: Rect) -> bool:
    """Same strict overlap predicate as patch_geometry.register."""
    af, at, al, ar = a
    bf, bt, bl, br = b
    return af < bt and at > bf and al < br and ar > bl


def intersection(a: Rect, b: Rect) -> dict[str, int] | None:
    if not intersects(a, b):
        return None
    return {
        "from_cm": max(a[0], b[0]),
        "to_cm": min(a[1], b[1]),
        "left_cm": max(a[2], b[2]),
        "right_cm": min(a[3], b[3]),
    }


def envelope(rects: list[Rect]) -> Rect:
    return (
        min(r[0] for r in rects),
        max(r[1] for r in rects),
        min(r[2] for r in rects),
        max(r[3] for r in rects),
    )


def contains(outer: Rect, inner: Rect) -> bool:
    return outer[0] <= inner[0] and outer[1] >= inner[1] and outer[2] <= inner[2] and outer[3] >= inner[3]


def rect_dict(r: Rect) -> dict[str, int]:
    return {"from_cm": r[0], "to_cm": r[1], "left_cm": r[2], "right_cm": r[3]}


def plan_reconciliation(reports: list[dict[str, Any]], active_patches: list[dict[str, Any]],
                        sheet_length_cm: int, sheet_width_cm: int) -> dict[str, Any]:
    """Return the deterministic reconciliation plan for loaded rows."""
    if not reports:
        raise DomainError(422, "At least one field report is required for reconciliation")

    report_rects = {r["report_ref"]: rect_of(r) for r in reports}
    merged = envelope(list(report_rects.values()))
    mf, mt, ml, mr = merged

    # 合并补丁仍须满足 50cm 接近/滑出余量与双车道约束。
    if not patch_geometry.RUNOUT_CM <= mf < mt <= sheet_length_cm - patch_geometry.RUNOUT_CM:
        raise DomainError(409, "Reconciled boundary needs 50 cm approach and runout inside the sheet")
    if not 0 <= ml < mr - 1 <= sheet_width_cm - 1:
        raise DomainError(409, "Reconciled boundary must leave two distinct lanes within the sheet")

    report_overlaps: list[dict[str, Any]] = []
    refs = [r["report_ref"] for r in reports]
    for i, ref_a in enumerate(refs):
        for ref_b in refs[i + 1:]:
            hit = intersection(report_rects[ref_a], report_rects[ref_b])
            if hit:
                report_overlaps.append({"reports": [ref_a, ref_b], "intersection": hit,
                                        "evidence_owner": "merged_patch"})

    contained: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    existing_overlaps: list[dict[str, Any]] = []
    for patch in active_patches:
        pr = rect_of(patch)
        hit = intersection(merged, pr)
        if hit is None:
            continue
        entry = {"patch_ref": patch["patch_ref"], "intersection": hit,
                 "geometry": rect_dict(pr)}
        existing_overlaps.append(entry)
        if contains(merged, pr):
            contained.append({**entry, "action": "supersede_old_boundary",
                              "reason": "Old boundary is fully inside the reconciled boundary"})
        else:
            partial.append(entry)

    if partial:
        refs_text = ", ".join(p["patch_ref"] for p in partial)
        raise DomainError(
            409,
            f"Reconciled boundary partially overlaps active patch(es) {refs_text}; "
            "trim reports explicitly before merging",
        )

    return {
        "merged_geometry": rect_dict(merged),
        "report_overlaps": report_overlaps,
        "existing_overlaps": existing_overlaps,
        "superseded_patches": contained,
    }


def invalidate_patch_evidence(conn, draw_code: str, patch_ref: str, rule_version: str,
                              reason: str, actor: str | None) -> list[str]:
    """Mark every comparison of a patch's throws invalid under a rule version."""
    tags = [row["throw_tag"] for row in conn.execute(
        "SELECT t.tag AS throw_tag FROM clearance_throws t "
        "WHERE t.draw_code=%s AND t.patch_ref=%s ORDER BY t.round_number, t.side",
        (draw_code, patch_ref),
    ).fetchall()]
    for tag in tags:
        conn.execute(
            "INSERT INTO evidence_validity(throw_tag,rule_version,valid,status,reason,decided_by) "
            "VALUES (%s,%s,false,'invalidated',%s,%s) "
            "ON CONFLICT (throw_tag) DO UPDATE SET rule_version=EXCLUDED.rule_version, "
            "valid=false, status='invalidated', reason=EXCLUDED.reason, "
            "decided_at=now(), decided_by=EXCLUDED.decided_by",
            (tag, rule_version, reason, actor),
        )
    return tags


def reconcile(conn, draw, data: ReconcileRequest, actor: str) -> dict[str, Any]:
    rule = conn.execute("SELECT rule_version FROM evidence_rules WHERE rule_version=%s",
                        (data.rule_version,)).fetchone()
    if rule is None:
        raise DomainError(404, f"Evidence rule {data.rule_version} is not registered")

    reports = conn.execute(
        "SELECT * FROM patch_reports WHERE draw_code=%s AND report_ref = ANY(%s) ORDER BY submitted_at, id",
        (draw["code"], data.report_refs),
    ).fetchall()
    if len(reports) != len(set(data.report_refs)):
        raise DomainError(404, "One or more field reports were not found for this draw")
    not_received = [r["report_ref"] for r in reports if r["status"] != "received"]
    if not_received:
        raise DomainError(409, f"Reports already resolved: {', '.join(not_received)}")

    merged_exists = conn.execute(
        "SELECT 1 FROM repair_patches WHERE draw_code=%s AND patch_ref=%s",
        (draw["code"], data.merged_patch_ref),
    ).fetchone()
    if merged_exists:
        raise DomainError(409, f"Merged patch ref {data.merged_patch_ref} already exists")

    sheet = sheets.get_sheet(conn, draw["sheet"])
    active_patches = conn.execute(
        "SELECT * FROM repair_patches WHERE draw_code=%s AND status='active' ORDER BY patch_ref",
        (draw["code"],),
    ).fetchall()
    plan = plan_reconciliation(reports, active_patches, sheet["length_cm"], sheet["width_cm"])
    geo = plan["merged_geometry"]

    merged = conn.execute(
        "INSERT INTO repair_patches(draw_code,patch_ref,from_cm,to_cm,left_cm,right_cm,"
        "sweep_log,current_round,status,boundary_revision,evidence_rule) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,1,'active',1,%s) RETURNING *",
        (draw["code"], data.merged_patch_ref, geo["from_cm"], geo["to_cm"],
         geo["left_cm"], geo["right_cm"], "LOG-RECON-" + data.rule_version, data.rule_version),
    ).fetchone()

    invalidated_tags: list[str] = []
    for old in plan["superseded_patches"]:
        old_ref = old["patch_ref"]
        conn.execute(
            "UPDATE repair_patches SET status='superseded', superseded_by=%s "
            "WHERE draw_code=%s AND patch_ref=%s",
            (data.merged_patch_ref, draw["code"], old_ref),
        )
        invalidated_tags.extend(invalidate_patch_evidence(
            conn, draw["code"], old_ref, data.rule_version,
            f"Old boundary {old_ref} superseded by reconciled boundary {data.merged_patch_ref} "
            f"under evidence rule {data.rule_version}; passes on the old boundary are void",
            actor,
        ))

    overlap_map = {
        "report_overlaps": plan["report_overlaps"],
        "existing_overlaps": plan["existing_overlaps"],
        "ownership": (
            "Overlap between selected reports is evidenced once by the merged patch "
            f"{data.merged_patch_ref}; overlaps with superseded patches are carried by the "
            "merged boundary and the old evidence is invalidated."
        ),
    }
    reconciliation = conn.execute(
        "INSERT INTO patch_reconciliations(draw_code,merged_patch_ref,rule_version,report_refs,"
        "geometry,overlap_map,invalidated_tags,created_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (draw["code"], data.merged_patch_ref, data.rule_version,
         Jsonb(data.report_refs), Jsonb(geo), Jsonb(overlap_map),
         Jsonb(invalidated_tags), actor),
    ).fetchone()

    for report in reports:
        conn.execute(
            "UPDATE patch_reports SET status='merged', resolution=%s "
            "WHERE draw_code=%s AND report_ref=%s",
            (f"Merged into {data.merged_patch_ref} under {data.rule_version}: {data.note}".strip(),
             draw["code"], report["report_ref"]),
        )

    return {
        "merged_patch": merged,
        "reports": [dict(r) for r in reports],
        "plan": plan,
        "invalidated_tags": invalidated_tags,
        "reconciliation": reconciliation,
    }


def list_reports(conn, code: str):
    return conn.execute(
        "SELECT * FROM patch_reports WHERE draw_code=%s ORDER BY submitted_at, id", (code,),
    ).fetchall()


def list_reconciliations(conn, code: str):
    rows = conn.execute(
        "SELECT * FROM patch_reconciliations WHERE draw_code=%s ORDER BY id", (code,),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("report_refs", "geometry", "overlap_map", "invalidated_tags"):
            if isinstance(item.get(key), str):
                import json
                item[key] = json.loads(item[key])
        result.append(item)
    return result
