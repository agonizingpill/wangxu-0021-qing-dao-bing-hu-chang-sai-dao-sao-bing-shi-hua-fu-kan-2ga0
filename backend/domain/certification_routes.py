"""Authorize resweep, accept the current round and issue the signed start card."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import draw_certification, repair_release, sheets

router = APIRouter(prefix="/draws/{code}", tags=["Resweep and start certification"])


@router.post("/patches/{patch}/resweep", status_code=201)
def resweep(code: sheets.Code, patch: sheets.Code, data: repair_release.Resweep, user=Depends(allow("admin"))):
    with transaction() as conn:
        sheets.get_draw(conn, code, change=True)
        return repair_release.repair(conn, code, patch, data, user["username"])


@router.post("/patches/{patch}/accept")
def accept(code: sheets.Code, patch: sheets.Code, user=Depends(allow("admin"))):
    with transaction() as conn:
        sheets.get_draw(conn, code, change=True)
        return repair_release.accept(conn, code, patch, user["username"])


@router.post("/start-card", status_code=201)
def certify(code: sheets.Code, data: draw_certification.StartCardIssue, user=Depends(allow("admin"))):
    with transaction() as conn:
        return draw_certification.certify(conn, sheets.get_draw(conn, code, change=True), data, user["username"])


@router.get("/start-card")
def start_card(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        card = conn.execute("SELECT * FROM draw_start_cards WHERE draw_code=%s", (code,)).fetchone()
        if card is None:
            raise DomainError(404, "Start card has not been issued")
        return card
