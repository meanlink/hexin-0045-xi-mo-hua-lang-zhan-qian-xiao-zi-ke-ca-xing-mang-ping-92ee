from fastapi import APIRouter

from domain import calibration_routes, case_routes, material_routes

router = APIRouter()
router.include_router(material_routes.router)
router.include_router(calibration_routes.router)
router.include_router(case_routes.router)
