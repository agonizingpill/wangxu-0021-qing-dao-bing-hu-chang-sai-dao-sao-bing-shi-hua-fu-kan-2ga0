"""Resweep after a failed comparison, or accept two independent lanes."""
from pydantic import BaseModel

from core.errors import DomainError
from domain import patch_geometry, sheets, trial_throws


class Resweep(BaseModel):
    repair_log: sheets.Code


def repair(conn, code, patch_ref, record, actor):
    patch = patch_geometry.get(conn, code, patch_ref)
    round_results = trial_throws.results(conn, code, patch_ref, patch["current_round"])
    if patch["accepted_by"] or not any(row["passed"] is False for row in round_results):
        raise DomainError(409, "Another sweep requires a failed comparison from the current round")
    if any(row["passed"] is None for row in round_results):
        raise DomainError(409, "Wait until all current-round comparisons have finished")
    number = patch["current_round"] + 1
    conn.execute(
        "UPDATE repair_patches SET current_round=%s WHERE draw_code=%s AND patch_ref=%s", (number, code, patch_ref)
    )
    return conn.execute(
        "INSERT INTO sweep_retests(draw_code,patch_ref,round_number,repair_log,authorized_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (code, patch_ref, number, record.repair_log, actor),
    ).fetchone()


def accept(conn, code, patch_ref, actor):
    patch = patch_geometry.get(conn, code, patch_ref)
    if patch["accepted_by"]:
        return patch
    passes = trial_throws.results(conn, code, patch_ref, patch["current_round"])
    if {row["side"] for row in passes if row["passed"]} != {"left", "right"}:
        raise DomainError(409, "Patch needs passing left and right throws in the same sweep round")
    return conn.execute(
        "UPDATE repair_patches SET accepted_by=%s WHERE draw_code=%s AND patch_ref=%s RETURNING *",
        (actor, code, patch_ref),
    ).fetchone()
