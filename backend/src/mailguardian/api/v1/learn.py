"""Learn endpoints: the classifier feedback loop (GLOSSARY: Learn).

Teaching happens through the message actions (mark spam/ham call the
controller's /learnspam and /learnham); this surface reports how the
loop is doing — learned counts, and a clear error when Rspamd cannot be
reached.
"""

from fastapi import APIRouter, HTTPException, status

from mailguardian.api.deps import AdminUserDep, RspamdControllerDep
from mailguardian.schemas.learn import LearnStatsRead
from mailguardian.services.rspamd import RspamdError

router = APIRouter(prefix="/learn", tags=["learn"])


@router.get("/stats")
async def learn_stats(
    _admin: AdminUserDep, rspamd: RspamdControllerDep
) -> LearnStatsRead:
    """Bayes learned counts from the Rspamd controller."""
    try:
        stat = await rspamd.stat()
    except RspamdError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Rspamd is unreachable: {exc}",
        ) from exc

    spam = next((s for s in stat.statfiles if "SPAM" in s.symbol.upper()), None)
    ham = next((s for s in stat.statfiles if "HAM" in s.symbol.upper()), None)
    return LearnStatsRead(
        rspamd_version=stat.version,
        learned_total=stat.learned,
        scanned_total=stat.scanned,
        spam_revision=spam.revision if spam else None,
        ham_revision=ham.revision if ham else None,
    )
