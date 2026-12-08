from fastapi import APIRouter

from app.api.superadmin import auth, billing, companies, monitoring, operations, users

router = APIRouter(prefix="/superadmin", include_in_schema=False)
router.include_router(auth.router)
router.include_router(companies.router)
router.include_router(billing.router)
router.include_router(users.router)
router.include_router(monitoring.router)
router.include_router(operations.router)
