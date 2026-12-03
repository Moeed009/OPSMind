"""Root router for platform Super Admin endpoints (/superadmin/*, hidden from public Swagger)."""
from fastapi import APIRouter

from app.api.superadmin import auth, companies, monitoring, users

router = APIRouter(prefix="/superadmin", include_in_schema=False)
router.include_router(auth.router)
router.include_router(companies.router)
router.include_router(users.router)
router.include_router(monitoring.router)
