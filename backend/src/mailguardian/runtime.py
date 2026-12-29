"""The composition root: one container for every entry point.

API routes (through the Annotated aliases in ``api/deps.py``), the
milter, the scheduler runner and ``mgctl`` all obtain their building
blocks from ``CoreContainer``. Declare new dependencies as providers
here; request them via ``Provide[CoreContainer.x]`` or a context block,
and never construct engines or clients inline elsewhere.
"""

from collections.abc import AsyncIterator

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession
from that_depends import BaseContainer, providers
from that_depends.providers.context_resources import ContextScopes

from mailguardian.config import Settings, get_settings
from mailguardian.services.geoip import GeoIPService
from mailguardian.services.rspamd import RspamdClient, make_rspamd_client


def build_session_factory(settings: Settings) -> async_sessionmaker[AsyncSession]:
    """The async engine and session factory, built from settings."""
    # SQL logging is driven by the unified logging setup: the
    # sqlalchemy.engine logger is chatty only under MG_DB_DEBUG
    # (see mailguardian/logging.py). echo=True would force the logger
    # to INFO and bypass that knob.
    engine = create_async_engine(
        settings.sqlalchemy_url,
        echo=False,
        pool_pre_ping=True,
    )
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def session_factory_engine(factory: async_sessionmaker[AsyncSession]) -> AsyncEngine:
    """The engine behind a session factory (for shutdown disposal)."""
    engine: AsyncEngine = factory.kw["bind"]
    return engine


async def open_db_session(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """One database session per context: a request, a job, a CLI run."""
    async with factory() as session:
        yield session


def build_rspamd_client(settings: Settings) -> RspamdClient:
    """A fresh Rspamd client (normal worker); the caller closes it."""
    return make_rspamd_client(
        base_url=settings.rspamd_url, password=settings.rspamd_password
    )


def build_rspamd_controller_client(settings: Settings) -> RspamdClient:
    """A fresh Rspamd client (controller worker); the caller closes it."""
    return make_rspamd_client(
        base_url=settings.rspamd_controller_url, password=settings.rspamd_password
    )


def build_redis_client(settings: Settings) -> Redis:
    """A fresh Redis client (the store Rspamd also reads); caller closes."""
    return Redis.from_url(settings.redis_url, decode_responses=True)


def build_geoip_service(settings: Settings) -> GeoIPService:
    """One GeoIP service for the process (#235).

    A singleton: the mmdb reader opens once and survives; the scheduler
    task reloads it after each database refresh.
    """
    return GeoIPService(
        settings.geoip_db_path,
        enabled=settings.geoip_enabled,
        license_key=settings.geoip_license_key,
    )


class CoreContainer(BaseContainer):
    """Everything the application is wired from."""

    default_scope = ContextScopes.ANY

    settings = providers.Singleton(get_settings)
    session_factory = providers.Singleton(build_session_factory, settings)
    db_session = providers.ContextResource(open_db_session, session_factory)
    rspamd_client = providers.Factory(build_rspamd_client, settings)
    rspamd_controller_client = providers.Factory(
        build_rspamd_controller_client, settings
    )
    redis_client = providers.Factory(build_redis_client, settings)
    geoip_service = providers.Singleton(build_geoip_service, settings)
