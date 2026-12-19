"""API v1 routers."""

from fastapi import APIRouter

from mailguardian.api.v1 import auth, domains, health, nodes, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(domains.router)
api_router.include_router(health.router)
api_router.include_router(nodes.router)
api_router.include_router(users.router)
