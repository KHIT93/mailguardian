"""Symbol endpoints: the metric made legible (GLOSSARY: Symbol, Metric).

Definitions and thresholds are read live from Rspamd's controller —
Rspamd owns them; the console explains and tunes per domain.
"""

from fastapi import APIRouter, HTTPException, status

from mailguardian.api.deps import AdminUserDep, RspamdControllerDep
from mailguardian.schemas.symbol import (
    MetricRead,
    MetricThreshold,
    SymbolGroup,
    SymbolRule,
)
from mailguardian.services.rspamd import RspamdError

router = APIRouter(prefix="/symbols", tags=["symbols"])


def _bad_gateway(exc: RspamdError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Rspamd is unreachable: {exc}",
    )


@router.get("")
async def list_symbols(
    _admin: AdminUserDep, rspamd: RspamdControllerDep
) -> list[SymbolGroup]:
    """Every symbol with its description and weight, grouped."""
    try:
        definitions = await rspamd.symbols()
    except RspamdError as exc:
        raise _bad_gateway(exc) from exc

    groups: dict[str, list[SymbolRule]] = {}
    for definition in definitions:
        groups.setdefault(definition.group, []).append(
            SymbolRule(
                symbol=definition.symbol,
                weight=definition.weight,
                description=definition.description,
            )
        )
    return [
        SymbolGroup(group=name, rules=rules)
        for name, rules in sorted(groups.items(), key=lambda item: item[0])
    ]


@router.get("/thresholds")
async def metric_thresholds(
    _admin: AdminUserDep, rspamd: RspamdControllerDep
) -> MetricRead:
    """The action thresholds of the metric, as Rspamd applies them."""
    try:
        thresholds = await rspamd.action_thresholds()
    except RspamdError as exc:
        raise _bad_gateway(exc) from exc

    return MetricRead(
        actions=[
            MetricThreshold(action=t.action, value=t.value) for t in thresholds
        ]
    )
