"""Issue a start card only after every active repair has valid bilateral evidence."""
from pydantic import BaseModel

from core.errors import DomainError
from domain.sheets import Code
from domain import trial_throws


class StartCardIssue(BaseModel):
    card_ref: Code


def certify(conn, draw, request, actor):
    patches = conn.execute(
        "SELECT patch_ref,accepted_by,status,current_round FROM repair_patches "
        "WHERE draw_code=%s ORDER BY patch_ref",
        (draw["code"],),
    ).fetchall()
    active = [row for row in patches if row["status"] == "active"]
    if not active:
        raise DomainError(409, "Draw has no active sweep patches to certify")
    if any(not row["accepted_by"] for row in active):
        raise DomainError(409, "All active marked patches must pass before issuing the draw start card")

    for row in active:
        results = trial_throws.results(conn, draw["code"], row["patch_ref"], row["current_round"])
        valid_sides = {
            item["side"] for item in results
            if item["passed"] is True and item["evidence_valid"] is not False
        }
        if valid_sides != {"left", "right"}:
            raise DomainError(
                409,
                f"Patch {row['patch_ref']} lacks current-round valid left and right evidence; "
                "superseded boundaries must not count toward the start card",
            )

    card = conn.execute(
        "INSERT INTO draw_start_cards(draw_code,card_ref,accepted_patches,certified_by) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (draw["code"], request.card_ref, len(active), actor),
    ).fetchone()
    conn.execute("UPDATE draw_sessions SET phase='certified' WHERE code=%s", (draw["code"],))
    return card
