"""Mark a freshly swept patch in longitudinal and cross-sheet coordinates."""
from pydantic import BaseModel

from core.errors import DomainError
from domain import sheets

RUNOUT_CM = 50


class PatchMark(BaseModel):
    patch_ref: sheets.Code
    from_cm: sheets.Coordinate
    to_cm: sheets.Coordinate
    left_cm: sheets.Coordinate
    right_cm: sheets.Coordinate
    sweep_log: sheets.Code


def register(conn, draw, data):
    sheet = sheets.get_sheet(conn, draw["sheet"])
    if not RUNOUT_CM <= data.from_cm < data.to_cm <= sheet["length_cm"] - RUNOUT_CM:
        raise DomainError(409, "Longitudinal patch needs 50 cm of test approach and runout inside the sheet")
    if not 0 <= data.left_cm < data.right_cm - 1 <= sheet["width_cm"] - 1:
        raise DomainError(409, "Patch boundaries must leave two distinct lanes within the sheet")
    overlapping = conn.execute(
        "SELECT 1 FROM repair_patches WHERE draw_code=%s AND from_cm<%s AND to_cm>%s "
        "AND left_cm<%s AND right_cm>%s LIMIT 1",
        (draw["code"], data.to_cm, data.from_cm, data.right_cm, data.left_cm),
    ).fetchone()
    if overlapping:
        raise DomainError(409, "This sweep patch overlaps another repair area in the draw")
    return conn.execute(
        "INSERT INTO repair_patches(draw_code,patch_ref,from_cm,to_cm,left_cm,right_cm,sweep_log) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (draw["code"], data.patch_ref, data.from_cm, data.to_cm, data.left_cm, data.right_cm, data.sweep_log),
    ).fetchone()


def get(conn, code, patch_ref):
    row = conn.execute(
        "SELECT * FROM repair_patches WHERE draw_code=%s AND patch_ref=%s", (code, patch_ref)
    ).fetchone()
    if row is None:
        raise DomainError(404, "Sweep patch not marked")
    return row


def crossed_side(sheet, patch, start, end, lane):
    if not 0 <= start <= patch["from_cm"] - RUNOUT_CM or not patch["to_cm"] + RUNOUT_CM <= end <= sheet["length_cm"]:
        raise DomainError(409, "Stone path must cross the marked patch with full approach and runout")
    if not patch["left_cm"] <= lane <= patch["right_cm"]:
        raise DomainError(409, "Stone lane falls outside the marked sweep patch")
    return "left" if 2 * lane < patch["left_cm"] + patch["right_cm"] else "right"
