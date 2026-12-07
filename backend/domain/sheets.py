"""Sheet dimensions and scheduled start for the affected stone set."""
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from core.errors import DomainError

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{2,35}$")]
Coordinate = Annotated[int, Field(ge=0, le=7000, strict=True)]
SpeedTrace = Annotated[list[Annotated[float, Field(ge=0, le=8)]], Field(min_length=10, max_length=60)]


class DrawRequest(BaseModel):
    code: Code
    sheet: Code
    stone_set: Code
    starts_at: datetime


def get_sheet(conn, code):
    row = conn.execute("SELECT * FROM sheets WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Curling sheet not registered")
    return row


def schedule(conn, data):
    get_sheet(conn, data.sheet)
    if data.starts_at.tzinfo is None:
        raise DomainError(422, "Supply the draw start with a time zone")
    return conn.execute(
        "INSERT INTO draw_sessions(code,sheet,stone_set,starts_at) VALUES (%s,%s,%s,%s) RETURNING *",
        (data.code, data.sheet, data.stone_set, data.starts_at),
    ).fetchone()


def get_draw(conn, code, *, change=False):
    lock = "FOR UPDATE" if change else "FOR SHARE"
    row = conn.execute(f"SELECT * FROM draw_sessions WHERE code=%s {lock}", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Draw session not scheduled")
    if change and row["phase"] != "ice_check":
        raise DomainError(409, "Draw has already been certified")
    return row
