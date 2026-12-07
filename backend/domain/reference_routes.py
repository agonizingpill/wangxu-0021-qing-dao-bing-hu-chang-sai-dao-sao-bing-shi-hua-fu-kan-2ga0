"""Register clean-sheet trajectories for a particular stone set."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import reference_book, sheets

router = APIRouter(tags=["Clean ice calibration throws"])


@router.post("/references", status_code=201)
def register(data: reference_book.CleanThrow, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return reference_book.add(conn, data)


@router.get("/draws/{code}/references")
def references(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        return {"reference_throws": reference_book.for_draw(conn, sheets.get_draw(conn, code))}
