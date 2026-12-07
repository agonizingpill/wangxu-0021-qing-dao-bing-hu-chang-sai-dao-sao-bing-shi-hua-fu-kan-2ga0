"""Mark damaged ice and inspect patch round history."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import patch_geometry, sheets

router = APIRouter(prefix="/draws/{code}/patches", tags=["Swept patch coordinates"])


@router.post("", status_code=201)
def mark(code: sheets.Code, data: patch_geometry.PatchMark, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return patch_geometry.register(conn, sheets.get_draw(conn, code, change=True), data)


@router.get("")
def patches(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        rows = conn.execute("SELECT * FROM repair_patches WHERE draw_code=%s ORDER BY patch_ref", (code,)).fetchall()
        return {"patches": rows}


@router.get("/{patch}")
def inspect(code: sheets.Code, patch: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        repair = patch_geometry.get(conn, code, patch)
        retests = conn.execute(
            "SELECT * FROM sweep_retests WHERE draw_code=%s AND patch_ref=%s ORDER BY round_number", (code, patch)
        ).fetchall()
        return {"repair": repair, "retests": retests}
