"""The narrow Rspamd HTTP client.

Every Rspamd HTTP call in the project goes through this module so that a
future Rspamd API change stays a single-file fix (ROADMAP watch item).
Scanning goes to the normal worker (``/checkv2``); everything else
(symbols, thresholds, statistics, learning) is served by the controller
worker, so the composition root builds one client per worker.
"""

import logging
from typing import Any

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Rspamd action → MailGuardian Verdict (GLOSSARY: Verdict, Metric).
VERDICT_BY_ACTION = {
    "no action": "deliver",
    "add header": "add_header",
    "rewrite subject": "add_header",
    "quarantine": "quarantine",
    "reject": "reject",
}


class RspamdError(Exception):
    """Rspamd was unreachable or misbehaved."""


class RspamdSymbol(BaseModel):
    """One symbol result (GLOSSARY: Symbol)."""

    name: str | None = None
    score: float = 0.0
    description: str | None = None
    options: list[str] = Field(default_factory=list)


class RspamdSymbolDef(BaseModel):
    """One symbol definition as the controller's ``/symbols`` reports it."""

    group: str = ""
    symbol: str = ""
    weight: float = 0.0
    description: str | None = None


class RspamdActionThreshold(BaseModel):
    """One action threshold in the metric (GLOSSARY: Threshold)."""

    action: str
    value: float = 0.0


class RspamdStatfile(BaseModel):
    """One Bayes statfile as the controller's ``/stat`` reports it."""

    symbol: str = ""
    revision: int = 0
    used: int = 0
    total: int = 0
    users: int = 0


class RspamdStat(BaseModel):
    """Parsed controller ``/stat``: the classifier feedback at a glance."""

    version: str | None = None
    scanned: int = 0
    learned: int = 0
    actions: dict[str, int] = {}
    statfiles: list[RspamdStatfile] = []


class RspamdCheckResult(BaseModel):
    """Parsed ``/checkV2`` response."""

    action: str = "no action"
    score: float | None = None
    required_score: float | None = None
    message_id: str | None = None
    digest: str | None = None
    symbols: dict[str, RspamdSymbol] = Field(default_factory=dict)

    @property
    def verdict(self) -> str | None:
        """The MailGuardian Verdict; None when the action is transient."""
        return VERDICT_BY_ACTION.get(self.action)

    @property
    def transient(self) -> bool:
        """soft reject and greylist ask the MTA to retry later."""
        return self.action in ("soft reject", "greylist")

    @property
    def rbl_symbols(self) -> dict[str, RspamdSymbol]:
        """Symbols from RBL lookups, mapped to RBL reports."""
        return {name: sym for name, sym in self.symbols.items() if name.startswith("RBL")}


class RspamdClient:
    """HTTP client for one Rspamd instance."""

    def __init__(
        self,
        base_url: str,
        *,
        password: str | None = None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Content-Type": "application/octet-stream"}
        if password:
            headers["Password"] = password
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def ping(self) -> bool:
        """Whether the worker answers ``/ping`` with a pong."""
        try:
            response = await self._client.get("/ping")
        except httpx.HTTPError:
            return False
        return response.status_code == 200 and "pong" in response.text.lower()

    async def _get_json(self, path: str) -> Any:
        """GET a JSON document; network and protocol failures raise."""
        try:
            response = await self._client.get(path)
        except httpx.HTTPError as exc:
            raise RspamdError(f"Rspamd unreachable: {exc}") from exc
        if response.status_code >= 400:
            raise RspamdError(f"Rspamd rejected the request: {response.status_code}")
        return response.json()

    async def symbols(self) -> list[RspamdSymbolDef]:
        """Every symbol in the metric, with descriptions (controller)."""
        data = await self._get_json("/symbols")
        definitions: list[RspamdSymbolDef] = []
        for group in data:
            for rule in group.get("rules", []):
                definitions.append(
                    RspamdSymbolDef(
                        group=group.get("group", ""),
                        symbol=rule.get("symbol", ""),
                        weight=float(rule.get("weight", 0.0)),
                        description=rule.get("description"),
                    )
                )
        return definitions

    async def action_thresholds(self) -> list[RspamdActionThreshold]:
        """The action thresholds of the metric (controller ``/actions``)."""
        data = await self._get_json("/actions")
        return [
            RspamdActionThreshold(action=item.get("action", ""), value=float(item.get("value", 0.0)))
            for item in data
        ]

    async def stat(self) -> RspamdStat:
        """Statistics incl. the Bayes feedback (controller ``/stat``)."""
        data = await self._get_json("/stat")
        return RspamdStat(
            version=data.get("version"),
            scanned=int(data.get("scanned", 0)),
            learned=int(data.get("learned", 0)),
            actions={str(k): int(v) for k, v in data.get("actions", {}).items()},
            statfiles=[
                RspamdStatfile(
                    symbol=statfile.get("symbol", ""),
                    revision=int(statfile.get("revision", 0)),
                    used=int(statfile.get("used", 0)),
                    total=int(statfile.get("total", 0)),
                    users=int(statfile.get("users", 0)),
                )
                for statfile in data.get("statfiles", [])
            ],
        )

    @staticmethod
    def _envelope_headers(
        *,
        sender: str | None,
        recipients: list[str],
        client_ip: str | None,
        helo: str | None,
        queue_id: str | None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {}
        if sender:
            headers["From"] = sender
        if recipients:
            # One Rcpt per recipient, comma-joined in one header.
            headers["Rcpt"] = ", ".join(recipients)
        if client_ip:
            headers["IP"] = client_ip
        if helo:
            headers["Helo"] = helo
        if queue_id:
            headers["Queue-Id"] = queue_id
        return headers

    async def check_v2(
        self,
        raw: bytes,
        *,
        sender: str | None,
        recipients: list[str],
        client_ip: str | None = None,
        helo: str | None = None,
        queue_id: str | None = None,
    ) -> RspamdCheckResult:
        """Ask Rspamd for the Verdict on one message."""
        headers = self._envelope_headers(
            sender=sender,
            recipients=recipients,
            client_ip=client_ip,
            helo=helo,
            queue_id=queue_id,
        )
        try:
            response = await self._client.post("/checkv2", content=raw, headers=headers)
        except httpx.HTTPError as exc:
            raise RspamdError(f"Rspamd unreachable: {exc}") from exc
        if response.status_code >= 500:
            raise RspamdError(f"Rspamd error {response.status_code}")
        if response.status_code >= 400:
            raise RspamdError(f"Rspamd rejected the request: {response.status_code}")
        data = response.json()
        symbols = {
            name: RspamdSymbol(
                name=sym.get("name"),
                score=float(sym.get("score", 0.0)),
                description=sym.get("description"),
                options=list(sym.get("options", [])),
            )
            for name, sym in data.get("symbols", {}).items()
        }
        return RspamdCheckResult(
            action=data.get("action", "no action"),
            score=data.get("score"),
            required_score=data.get("required_score"),
            message_id=data.get("message-id"),
            digest=data.get("digest"),
            symbols=symbols,
        )

    async def _learn(
        self,
        endpoint: str,
        raw: bytes,
        *,
        sender: str | None,
        recipients: list[str],
        client_ip: str | None = None,
    ) -> bool:
        """Teach the Bayes classifier (GLOSSARY: Learn); True when learned."""
        headers = self._envelope_headers(
            sender=sender, recipients=recipients, client_ip=client_ip, helo=None, queue_id=None
        )
        try:
            response = await self._client.post(endpoint, content=raw, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("Rspamd %s failed: %s", endpoint, exc)
            return False
        # 406: already learned with the same fingerprint.
        return response.status_code == 200

    async def learn_spam(
        self,
        raw: bytes,
        *,
        sender: str | None,
        recipients: list[str],
        client_ip: str | None = None,
    ) -> bool:
        return await self._learn(
            "/learnspam", raw, sender=sender, recipients=recipients, client_ip=client_ip
        )

    async def learn_ham(
        self,
        raw: bytes,
        *,
        sender: str | None,
        recipients: list[str],
        client_ip: str | None = None,
    ) -> bool:
        return await self._learn(
            "/learnham", raw, sender=sender, recipients=recipients, client_ip=client_ip
        )


def make_rspamd_client(
    *,
    base_url: str,
    password: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RspamdClient:
    """Build a client from configuration (transport override for tests)."""
    return RspamdClient(base_url, password=password, transport=transport)
