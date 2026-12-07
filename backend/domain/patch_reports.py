"""Field submissions of newly reported sweep areas (intake ledger).

Unlike ``repair_patches`` these are claims, so overlapping reports are accepted
here and adjudicated later by ``domain.reconciliation``. Two operators may submit
concurrently; the draw row lock taken by the route serializes the transactions
while each report remains an independent, timestamped record.
"""
from pydantic import BaseModel

from domain import sheets


class PatchReportMark(BaseModel):
    report_ref: sheets.Code
    from_cm: sheets.Coordinate
    to_cm: sheets.Coordinate
    left_cm: sheets.Coordinate
    right_cm: sheets.Coordinate
    sweep_log: sheets.Code


def add_report(conn, draw, data: PatchReportMark, actor: str) -> dict:
    if data.to_cm <= data.from_cm or data.right_cm - data.left_cm < 2:
        from core.errors import DomainError
        raise DomainError(409, "Report needs longitudinal span and at least 2 cm lateral width")
    sheet = sheets.get_sheet(conn, draw["sheet"])
    if data.to_cm > sheet["length_cm"] or data.right_cm > sheet["width_cm"]:
        from core.errors import DomainError
        raise DomainError(409, "Reported boundaries fall outside the sheet")
    return conn.execute(
        "INSERT INTO patch_reports(draw_code,report_ref,reporter,from_cm,to_cm,left_cm,right_cm,"
        "sweep_log) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (draw["code"], data.report_ref, actor, data.from_cm, data.to_cm,
         data.left_cm, data.right_cm, data.sweep_log),
    ).fetchone()
