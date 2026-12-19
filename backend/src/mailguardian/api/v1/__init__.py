"""API v1 routers."""

from fastapi import APIRouter

from mailguardian.api.v1 import auth, health, nodes

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(health.router)
api_router.include_router(nodes.router)
