"""Curling draw and ice-repair API."""
from fastapi import APIRouter

from domain import (
    certification_routes,
    draw_routes,
    evidence_routes,
    patch_routes,
    reference_routes,
    trial_routes,
)

router = APIRouter()
for module in (
    draw_routes,
    reference_routes,
    patch_routes,
    trial_routes,
    certification_routes,
    evidence_routes,
):
    router.include_router(module.router)
router.include_router(evidence_routes.rules_router)
