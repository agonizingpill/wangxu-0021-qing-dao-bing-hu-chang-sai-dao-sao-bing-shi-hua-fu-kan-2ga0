"""Surface inventory and draw scheduling."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import sheets

router = APIRouter(tags=["Sheets and draws"])


@router.get("/sheets")
def sheets_inventory(_user=Depends(allow())):
    with transaction() as conn:
        return {"sheets": conn.execute("SELECT * FROM sheets ORDER BY code").fetchall()}


@router.post("/draws", status_code=201)
def schedule(data: sheets.DrawRequest, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return sheets.schedule(conn, data)


@router.get("/draws/{code}")
def draw(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        return sheets.get_draw(conn, code)
