"""Issue a start card only after every marked repair has been accepted."""
from pydantic import BaseModel

from core.errors import DomainError
from domain.sheets import Code


class StartCardIssue(BaseModel):
    card_ref: Code


def certify(conn, draw, request, actor):
    patches = conn.execute(
        "SELECT patch_ref,accepted_by FROM repair_patches WHERE draw_code=%s ORDER BY patch_ref",
        (draw["code"],),
    ).fetchall()
    if not patches or any(not row["accepted_by"] for row in patches):
        raise DomainError(409, "All marked patches must pass before issuing the draw start card")
    card = conn.execute(
        "INSERT INTO draw_start_cards(draw_code,card_ref,accepted_patches,certified_by) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (draw["code"], request.card_ref, len(patches), actor),
    ).fetchone()
    conn.execute("UPDATE draw_sessions SET phase='certified' WHERE code=%s", (draw["code"],))
    return card
