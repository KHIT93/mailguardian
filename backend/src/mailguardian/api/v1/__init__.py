"""API v1 routers."""

from fastapi import APIRouter

from mailguardian.api.v1 import health, nodes

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(nodes.router)
