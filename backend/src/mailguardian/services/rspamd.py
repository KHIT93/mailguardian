"""The narrow Rspamd HTTP client.

Every Rspamd HTTP call in the project goes through this module so that a
future Rspamd API change stays a single-file fix (ROADMAP watch item).
Endpoints used: ``/checkv2``, ``/learnspam``, ``/learnham``.
"""

import logging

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
