"""Collect instrumented throws crossing both halves of the marked repair."""
from pydantic import BaseModel

from core.errors import DomainError
from core.jobs import enqueue
from domain import patch_geometry, reference_book, sheets, trajectory_dtw


class TestThrow(BaseModel):
    tag: sheets.Code
    stone_id: sheets.Code
    lane_cm: sheets.Coordinate
    from_cm: sheets.Coordinate
    to_cm: sheets.Coordinate
    speed_ms: sheets.SpeedTrace


def add(conn, draw, patch_ref, data):
    patch = patch_geometry.get(conn, draw["code"], patch_ref)
    if patch["accepted_by"]:
        raise DomainError(409, "Sweep patch already has accepted throws")
    side = patch_geometry.crossed_side(sheets.get_sheet(conn, draw["sheet"]), patch, data.from_cm,
                                      data.to_cm, data.lane_cm)
    reference_book.validate_trace(data.speed_ms)
    if len([r for r in reference_book.for_draw(conn, draw) if abs(len(r["speed_ms"]) - len(data.speed_ms)) <= 3]) < 4:
        raise DomainError(409, "Four matched clean-ice reference traces are required for this set and cadence")
    trial = conn.execute(
        "INSERT INTO clearance_throws(tag,draw_code,patch_ref,round_number,stone_id,side,lane_cm,from_cm,to_cm,"
        "speed_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (data.tag, draw["code"], patch_ref, patch["current_round"], data.stone_id, side, data.lane_cm,
         data.from_cm, data.to_cm, data.speed_ms),
    ).fetchone()
    job = enqueue(conn, "compare_curling_throw", {"tag": data.tag})
    return {"throw": trial, "job": job}


def run_comparison(conn, tag):
    trial = conn.execute("SELECT * FROM clearance_throws WHERE tag=%s", (tag,)).fetchone()
    if trial is None:
        raise DomainError(404, "Instrumented throw not found")
    draw = sheets.get_draw(conn, trial["draw_code"], change=True)
    result = trajectory_dtw.compare(trial["speed_ms"], reference_book.for_draw(conn, draw))
    comparison = conn.execute(
        "INSERT INTO throw_comparisons(throw_tag,best_reference,distance,pass_limit,passed,samples,training_digest) "
        "VALUES (%(tag)s,%(best_reference)s,%(distance)s,%(pass_limit)s,%(passed)s,%(samples)s,%(training_digest)s) "
        "RETURNING *",
        {"tag": tag, **result},
    ).fetchone()
    # Every computed comparison starts valid under the draw's active evidence rule;
    # boundary reconciliation / rule activation may later invalidate it.
    conn.execute(
        "INSERT INTO evidence_validity(throw_tag,rule_version,valid,status,reason,decided_by) "
        "VALUES (%s,%s,true,'valid','Comparison recorded under the active evidence rule',NULL) "
        "ON CONFLICT (throw_tag) DO UPDATE SET rule_version=EXCLUDED.rule_version, "
        "valid=true, status='valid', reason=EXCLUDED.reason, decided_at=now()",
        (tag, draw["active_rule"]),
    )
    return comparison


def results(conn, code, patch_ref, round_number=None):
    return conn.execute(
        "SELECT t.tag,t.stone_id,t.side,t.lane_cm,t.round_number,c.best_reference,c.distance,"
        "c.pass_limit,c.passed,v.rule_version AS validity_rule,v.valid AS evidence_valid,"
        "v.status AS validity_status,v.reason AS validity_reason "
        "FROM clearance_throws t LEFT JOIN throw_comparisons c ON c.throw_tag=t.tag "
        "LEFT JOIN evidence_validity v ON v.throw_tag=t.tag "
        "WHERE t.draw_code=%s AND t.patch_ref=%s AND (%s::int IS NULL OR t.round_number=%s) "
        "ORDER BY t.round_number,t.side",
        (code, patch_ref, round_number, round_number),
    ).fetchall()
