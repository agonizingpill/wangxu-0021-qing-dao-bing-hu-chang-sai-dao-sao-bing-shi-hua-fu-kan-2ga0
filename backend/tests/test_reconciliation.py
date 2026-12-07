"""Pure-logic tests for overlap reconciliation and DTW pass/fail shaping."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.reconciliation import intersection, plan_reconciliation, contains
from domain.trajectory_dtw import compare

SHEET_LEN = 4570
SHEET_WIDTH = 495


def report(ref, f, t, lc, rc):
    return {"report_ref": ref, "from_cm": f, "to_cm": t, "left_cm": lc, "right_cm": rc}


def patch(ref, f, t, lc, rc, status="active"):
    return {"patch_ref": ref, "from_cm": f, "to_cm": t, "left_cm": lc, "right_cm": rc, "status": status}


def test_duplicate_reports_merge_to_single_envelope():
    a = report("RPT-A", 1180, 1480, 75, 245)
    b = report("RPT-B", 980, 1260, 70, 250)
    plan = plan_reconciliation([a, b], [], SHEET_LEN, SHEET_WIDTH)
    assert plan["merged_geometry"] == {"from_cm": 980, "to_cm": 1480, "left_cm": 70, "right_cm": 250}
    assert len(plan["report_overlaps"]) == 1
    ov = plan["report_overlaps"][0]["intersection"]
    assert ov == {"from_cm": 1180, "to_cm": 1260, "left_cm": 75, "right_cm": 245}
    assert plan["report_overlaps"][0]["evidence_owner"] == "merged_patch"


def test_original_boundary_contained_is_superseded_and_untouched_patch_kept():
    a = report("RPT-A", 1180, 1480, 75, 245)
    b = report("RPT-B", 980, 1260, 70, 250)
    old_north = patch("P-LOG-0840", 1000, 1250, 75, 245)
    untouched = patch("P-LOG-0839", 2000, 2240, 100, 260)
    plan = plan_reconciliation([a, b], [old_north, untouched], SHEET_LEN, SHEET_WIDTH)
    superseded = [p["patch_ref"] for p in plan["superseded_patches"]]
    assert superseded == ["P-LOG-0840"]
    overlapped = {e["patch_ref"] for e in plan["existing_overlaps"]}
    assert overlapped == {"P-LOG-0840"}
    assert contains(plan["merged_geometry"] and (980, 1480, 70, 250), (1000, 1250, 75, 245))


def test_partial_overlap_is_rejected_for_manual_trim():
    a = report("RPT-A", 1000, 1300, 75, 245)
    # Existing patch only partially intersects the envelope (different lateral band).
    existing = patch("P-X", 1200, 1500, 200, 320)
    try:
        plan_reconciliation([a], [existing], SHEET_LEN, SHEET_WIDTH)
    except Exception as exc:  # DomainError
        assert exc.status == 409
    else:
        raise AssertionError("partial overlap must raise")


def test_intersection_strict_boundary_touch_is_not_overlap():
    assert intersection((1000, 1250, 75, 245), (1250, 1480, 75, 245)) is None


def _refs():
    base = [2.90, 2.73, 2.57, 2.40, 2.25, 2.09, 1.94, 1.79, 1.66, 1.52, 1.40, 1.29]
    return [{"ref": f"CLEAN-{i}", "speed_ms": [round(s + (i - 4) * 0.008, 3) for s in base]}
            for i in range(8)]


def test_clean_trace_passes_and_sudden_drop_fails():
    refs = _refs()
    clean = refs[0]["speed_ms"]
    ok = compare(clean, refs)
    assert ok["passed"] is True and ok["distance"] <= ok["pass_limit"]

    bad = [2.90, 2.73, 2.57, 2.40, 2.25, 1.45, 0.92, 0.80, 0.72, 0.66, 0.60, 0.55]
    fail = compare(bad, refs)
    assert fail["passed"] is False and fail["distance"] > fail["pass_limit"]
