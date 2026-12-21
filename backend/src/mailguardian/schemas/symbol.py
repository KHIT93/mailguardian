"""Symbol API schemas (GLOSSARY: Symbol, Metric, Threshold).

Rspamd owns the definitions; these shapes carry what its controller
reports to the console.
"""

from pydantic import BaseModel


class SymbolRule(BaseModel):
    """One symbol definition as Rspamd's metric carries it."""

    symbol: str
    weight: float = 0.0
    description: str | None = None


class SymbolGroup(BaseModel):
    """Symbols grouped as Rspamd reports them."""

    group: str
    rules: list[SymbolRule] = []


class MetricThreshold(BaseModel):
    """One action threshold in the metric (GLOSSARY: Threshold)."""

    action: str
    value: float


class MetricRead(BaseModel):
    """The metric's action thresholds as Rspamd applies them globally."""

    actions: list[MetricThreshold] = []
