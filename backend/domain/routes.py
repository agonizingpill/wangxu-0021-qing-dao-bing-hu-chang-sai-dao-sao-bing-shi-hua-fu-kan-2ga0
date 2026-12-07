"""Curling draw and ice-repair API."""
from fastapi import APIRouter

from domain import certification_routes, draw_routes, patch_routes, reference_routes, trial_routes

router = APIRouter()
for module in (draw_routes, reference_routes, patch_routes, trial_routes, certification_routes):
    router.include_router(module.router)
