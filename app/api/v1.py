"""Assembles module routers under /api/v1."""

from fastapi import APIRouter

from app.modules.accounts.router import router as accounts_router

api_router = APIRouter()

api_router.include_router(accounts_router, prefix="/auth", tags=["auth"])
