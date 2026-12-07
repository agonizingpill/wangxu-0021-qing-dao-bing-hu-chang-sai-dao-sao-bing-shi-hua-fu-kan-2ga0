"""Send path-aware trial throws to the comparison worker and view their results."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import patch_geometry, sheets, trial_throws

router = APIRouter(prefix="/draws/{code}/patches/{patch}/throws", tags=["Instrumented trial slides"])


@router.post("", status_code=202)
def collect(code: sheets.Code, patch: sheets.Code, data: trial_throws.TestThrow,
            _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return trial_throws.add(conn, sheets.get_draw(conn, code, change=True), patch, data)


@router.get("")
def trials(code: sheets.Code, patch: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        patch_geometry.get(conn, code, patch)
        return {"throws": trial_throws.results(conn, code, patch)}
