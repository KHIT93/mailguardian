"""Learn feedback schemas (GLOSSARY: Learn)."""

from pydantic import BaseModel


class LearnStatsRead(BaseModel):
    """The Bayes feedback loop at a glance, as Rspamd reports it."""

    rspamd_version: str | None
    learned_total: int
    scanned_total: int
    # Statfile revisions: how many spam/ham learns each class carries.
    spam_revision: int | None
    ham_revision: int | None
