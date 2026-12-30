"""Versioned instance configuration and setup safe defaults (#241).

One singleton ``InstanceConfig`` row carries a ``version`` and the
``values`` document. ``upgrade_config`` walks an older document forward
to ``CURRENT_CONFIG_VERSION``: every release that changes the document
adds a step to ``CONFIG_UPGRADE_STEPS`` so ``mgctl upgrade`` migrates
existing installs after Alembic has moved the schema.
"""

from collections.abc import Callable
from copy import deepcopy
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import InstanceConfig

CONFIG_ROW_ID = 1
CURRENT_CONFIG_VERSION = 3

# The conservative first-run baseline: the additive Signal Engine on,
# everything that reaches outside the box (GeoIP download, outbound
# relaying) off until an operator explicitly enables it. Quarantine
# retention (#268) is the one knob with teeth: held mail the operator
# has not looked at is deleted after a week. The digest's default
# frequency (#269) only matters once MG_NOTIFY_DIGEST_ENABLED turns
# the class on.
SAFE_DEFAULTS: dict[str, Any] = {
    "signals_enabled": True,
    "geoip_enabled": False,
    "outbound_enabled": False,
    "quarantine_retention_days": 7,
    "digest_frequency": "daily",
}

# {from_version: step} — each step transforms ``values`` into the next
# version's shape. Version 1 is the initial shape, so there is no step
# before it yet; future releases append entries here.
CONFIG_UPGRADE_STEPS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    # v1 → v2 (#268): the document gains quarantine retention. The
    # default fill in ``upgrade_payload`` would cover it; the step
    # keeps the version trail honest for installs that inspect it.
    1: lambda values: {
        **values,
        "quarantine_retention_days": values.get("quarantine_retention_days", 7),
    },
    # v2 → v3 (#269): the digest's default frequency, for when the
    # operator enables the class.
    2: lambda values: {
        **values,
        "digest_frequency": values.get("digest_frequency", "daily"),
    },
}


def upgrade_payload(version: int, values: dict[str, Any] | None) -> tuple[int, dict[str, Any]]:
    """Return ``(version, values)`` brought forward to the current shape.

    Missing safe-default keys are filled in without overwriting existing
    values, so a document from an older release gains new settings
    conservatively rather than losing them.
    """
    upgraded = deepcopy(values or {})
    for key, default in SAFE_DEFAULTS.items():
        upgraded.setdefault(key, deepcopy(default))
    while version < CURRENT_CONFIG_VERSION:
        step = CONFIG_UPGRADE_STEPS.get(version)
        if step is not None:
            upgraded = step(upgraded)
        version += 1
    return version, upgraded


async def get_config(session: AsyncSession) -> InstanceConfig | None:
    """The singleton configuration row, or None before it is created."""
    return await session.get(InstanceConfig, CONFIG_ROW_ID)


async def get_or_create_config(session: AsyncSession) -> InstanceConfig:
    """Fetch the singleton, creating it at the current version if absent."""
    config = await get_config(session)
    if config is not None:
        return config
    config = InstanceConfig(
        id=CONFIG_ROW_ID,
        version=CURRENT_CONFIG_VERSION,
        values=deepcopy(SAFE_DEFAULTS),
    )
    session.add(config)
    await session.flush()
    return config


async def upgrade_config(session: AsyncSession) -> InstanceConfig:
    """Create or migrate the singleton document to the current version."""
    config = await get_or_create_config(session)
    version, values = upgrade_payload(config.version, config.values)
    config.version = version
    config.values = values
    session.add(config)
    await session.flush()
    return config
