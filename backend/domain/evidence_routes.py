"""Evidence rule catalog, concurrent field reports and overlap reconciliation API."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import evidence_rules, patch_reports, reconciliation, sheets

router = APIRouter(tags=["Evidence rules and reconciliation"])

rules_router = APIRouter(prefix="/evidence-rules", tags=["Evidence rules"])


@rules_router.post("", status_code=201)
def register_rule(data: evidence_rules.EvidenceRuleCreate, user=Depends(allow("admin"))):
    with transaction() as conn:
        return evidence_rules.register_rule(conn, data, user["username"])


@rules_router.get("")
def list_rules(_user=Depends(allow())):
    with transaction() as conn:
        return {"rules": evidence_rules.list_rules(conn)}


@router.post("/draws/{code}/patch-reports", status_code=201)
def submit_report(code: sheets.Code, data: patch_reports.PatchReportMark,
                  user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        draw = sheets.get_draw(conn, code, change=True)
        return patch_reports.add_report(conn, draw, data, user["username"])


@router.get("/draws/{code}/patch-reports")
def reports(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        return {"reports": reconciliation.list_reports(conn, code)}


@router.post("/draws/{code}/reconcile", status_code=201)
def reconcile(code: sheets.Code, data: reconciliation.ReconcileRequest,
              user=Depends(allow("admin"))):
    with transaction() as conn:
        draw = sheets.get_draw(conn, code, change=True)
        return reconciliation.reconcile(conn, draw, data, user["username"])


@router.get("/draws/{code}/reconciliations")
def reconciliations(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        sheets.get_draw(conn, code)
        return {"reconciliations": reconciliation.list_reconciliations(conn, code)}


@router.post("/draws/{code}/evidence-rule")
def activate_rule(code: sheets.Code, data: evidence_rules.DrawRuleActivation,
                  user=Depends(allow("admin"))):
    with transaction() as conn:
        draw = sheets.get_draw(conn, code, change=True)
        return evidence_rules.apply_draw_rule(conn, draw, data.rule_version, user["username"])


@router.get("/draws/{code}/certification-report")
def certification_report(code: sheets.Code, _user=Depends(allow())):
    with transaction() as conn:
        return evidence_rules.certification_report(conn, code)
