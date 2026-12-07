"""Stable-batch trajectories from clean ice with the same track and stone set."""
from pydantic import BaseModel

from core.errors import DomainError
from domain import sheets


class CleanThrow(BaseModel):
    ref: sheets.Code
    sheet: sheets.Code
    stone_set: sheets.Code
    speed_ms: sheets.SpeedTrace


def validate_trace(speeds):
    if speeds[0] < 0.5 or max(speeds) - min(speeds) < 0.25:
        raise DomainError(409, "A moving stone deceleration trace is required")


def add(conn, data):
    sheets.get_sheet(conn, data.sheet)
    validate_trace(data.speed_ms)
    return conn.execute(
        "INSERT INTO clean_reference_throws(ref,sheet,stone_set,speed_ms) VALUES (%s,%s,%s,%s) RETURNING *",
        (data.ref, data.sheet, data.stone_set, data.speed_ms),
    ).fetchone()


def for_draw(conn, draw):
    return conn.execute(
        "SELECT ref,speed_ms FROM clean_reference_throws WHERE sheet=%s AND stone_set=%s ORDER BY ref LIMIT 80",
        (draw["sheet"], draw["stone_set"]),
    ).fetchall()
