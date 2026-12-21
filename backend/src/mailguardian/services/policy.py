"""Policy rendering: database rows → the Redis maps Rspamd enforces live.

Rspamd owns the Verdict, including list policy and per-domain tuning
(ROADMAP Phase 2): the database is the record of truth, and this module
re-renders it into the Redis data Rspamd reads —

- allow/block entries into ``multimap`` hashes: global entries into
  ``mg:<kind>:<type>``, per-domain entries into
  ``mg:<kind>:<type>:<domain>`` dependent hashes;
- per-domain Domain Policy into ``mg:setting:domain:<domain>`` string
  keys holding a settings ``apply`` JSON blob (thresholds, symbol
  weights), read per message by the maintained ``settings_redis``
  handler.

Every policy mutation triggers a sync; a scheduler job re-renders
periodically so a Redis flush or outage self-heals. No Postfix restart
is ever involved. The matching Rspamd rules are maintained by this
project in ``installer/rspamd/local.d/multimap.conf`` (block rules
declared before allow rules, so a block beats an allow) and
``installer/rspamd/rspamd.conf.override``.
"""

import ipaddress
import json
import logging
from typing import Any

from redis.asyncio import Redis
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Domain, DomainPolicy, ListEntry
from mailguardian.services.rspamd import RspamdCheckResult

logger = logging.getLogger(__name__)

# The multimap symbols defined in installer/rspamd/local.d/multimap.conf.
ALLOW_SYMBOL_PREFIX = "MG_ALLOW"
BLOCK_SYMBOL_PREFIX = "MG_BLOCK"

# Only keys under these prefixes belong to MailGuardian policy; scan and
# stale-deletion never touch anything else in the shared Redis.
SCAN_PATTERNS = ("mg:allow:*", "mg:block:*", "mg:setting:*")

# Per-domain settings blobs, read by the settings_redis handler.
SETTING_KEY_PREFIX = "mg:setting:domain:"

# Rspamd's action names inside a settings "actions" block (note the
# space — never an underscore), keyed by the DomainPolicy field.
ACTION_NAMES = {
    "reject_score": "reject",
    "add_header_score": "add header",
    "quarantine_score": "quarantine",
    "greylist_score": "greylist",
}


def _host_kind(value: str) -> str:
    """Classify a host entry: ``"ip"`` for addresses/CIDR, else hostname."""
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return "host"
    return "ip"


async def collect_policy_maps(session: AsyncSession) -> dict[str, dict[str, str]]:
    """Group every list entry into the Redis hashes Rspamd reads.

    Returns ``{hash_key: {field: value}}``. Sender and domain entries
    keep their value as the hash field; host entries are split between
    the ``ip`` and ``host`` (hostname) maps by parsing the value.
    """
    entries = (await session.exec(select(ListEntry))).all()
    domain_names: dict[int, str] = {
        domain.id: domain.name.lower()
        for domain in (await session.exec(select(Domain))).all()
    }

    maps: dict[str, dict[str, str]] = {}
    for entry in entries:
        kind = entry.kind  # allow | block
        if entry.entry_type == "host":
            entry_kind = _host_kind(entry.value)
        else:
            entry_kind = entry.entry_type  # sender | domain
        field = entry.value.strip().lower()
        scope = domain_names.get(entry.domain_id) if entry.domain_id else None
        key = f"mg:{kind}:{entry_kind}" + (f":{scope}" if scope else "")
        maps.setdefault(key, {})[field] = "1"
    return maps


async def collect_domain_settings(session: AsyncSession) -> dict[str, str]:
    """Every Domain Policy as a Redis settings blob.

    Returns ``{redis_key: json}`` where the JSON is the ``apply`` block
    Rspamd expects from a ``settings_redis`` hit: ``actions`` thresholds
    and ``symbols`` weight overrides. Domains whose policy carries no
    effective values render nothing (their Verdicts inherit the global
    thresholds).
    """
    rows = await session.exec(select(DomainPolicy, Domain).join(Domain))
    blobs: dict[str, str] = {}
    for policy, domain in rows.all():
        actions = {}
        for field, action in ACTION_NAMES.items():
            value = getattr(policy, field)
            if value is not None:
                actions[action] = float(value)
        apply: dict[str, Any] = {}
        if actions:
            apply["actions"] = actions
        if policy.symbol_scores:
            apply["symbols"] = {k: float(v) for k, v in policy.symbol_scores.items()}
        if not apply:
            continue
        blobs[SETTING_KEY_PREFIX + domain.name.lower()] = json.dumps(apply)
    return blobs


async def sync_policy(session: AsyncSession, redis: Redis) -> dict[str, int]:
    """Make Redis match the database: replace the policy data atomically.

    Every known policy hash and settings key is deleted and re-written
    from the database state (HSET alone would merge and keep deleted
    entries alive), and the whole swap runs in one pipeline so Rspamd's
    periodic map polls never observe a half-rendered policy.
    """
    target_hashes = await collect_policy_maps(session)
    target_settings = await collect_domain_settings(session)
    existing: list[str] = []
    for pattern in SCAN_PATTERNS:
        async for key in redis.scan_iter(match=pattern):
            existing.append(key)

    pipe = redis.pipeline(transaction=True)
    if existing:
        pipe.delete(*existing)
    for key, fields in target_hashes.items():
        pipe.hset(key, mapping=fields)
    for key, blob in target_settings.items():
        pipe.set(key, blob)
    await pipe.execute()

    summary = {
        "hashes": len(target_hashes),
        "entries": sum(len(f) for f in target_hashes.values()),
        "settings": len(target_settings),
    }
    logger.info("Policy maps synced: %s", summary)
    return summary


async def best_effort_sync(session: AsyncSession, redis: Redis) -> bool:
    """Sync after a list mutation; a Redis outage must not fail the API."""
    try:
        await sync_policy(session, redis)
    except Exception:  # noqa: BLE001 — the DB stays the source of truth
        logger.warning("Policy sync to Redis failed", exc_info=True)
        return False
    return True


def flags_from_result(result: RspamdCheckResult | None) -> tuple[bool, bool]:
    """The allow/block marks for one message, from its scan symbols.

    Rspamd's multimap rules insert ``MG_ALLOW_*`` / ``MG_BLOCK_*``
    symbols when a list matched; those symbols are the evidence the
    console shows next to the Verdict.
    """
    if result is None:
        return False, False
    allow = any(name.startswith(ALLOW_SYMBOL_PREFIX) for name in result.symbols)
    block = any(name.startswith(BLOCK_SYMBOL_PREFIX) for name in result.symbols)
    return allow, block
