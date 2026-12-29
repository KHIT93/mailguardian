"""API v1 routers."""

from fastapi import APIRouter

from mailguardian.api.v1 import (
    api_tokens,
    audit_log,
    auth,
    dashboard,
    domain_policies,
    domains,
    health,
    learn,
    list_entries,
    messages,
    nodes,
    notifications,
    scheduler,
    setup,
    stats,
    symbols,
    transport_log,
    users,
)

api_router = APIRouter()
api_router.include_router(api_tokens.router)
api_router.include_router(audit_log.router)
api_router.include_router(auth.router)
api_router.include_router(dashboard.router)
api_router.include_router(domain_policies.router)
api_router.include_router(domains.router)
api_router.include_router(health.router)
api_router.include_router(learn.router)
api_router.include_router(list_entries.router)
api_router.include_router(messages.router)
api_router.include_router(nodes.router)
api_router.include_router(notifications.router)
api_router.include_router(scheduler.router)
api_router.include_router(setup.router)
api_router.include_router(stats.router)
api_router.include_router(symbols.router)
api_router.include_router(transport_log.router)
api_router.include_router(users.router)
