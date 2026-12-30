"""The inline milter: the single decision point (GLOSSARY: Milter).

Postfix speaks the milter protocol; MailGuardian captures envelope and
message, asks Rspamd for the Verdict, registers everything, and
enforces the outcome:

- reject        → REJECT (SMTP 5xx)
- quarantine    → stored by MailGuardian, then DISCARD (not delivered)
- add_header    → deliver with X-MailGuardian headers appended
- deliver       → ACCEPT
- soft reject / greylist → tempfail, the MTA retries
- Rspamd unreachable or internal error → tempfail (fail closed: mail
  is deferred rather than delivered unscanned)

Run standalone: ``mg-milter`` (after ``mgctl``-style configuration).
On a node in the agent role (#240) the same process also hosts that
node's task runner — heartbeat, command poll, local log tails —
because there is no API process there to own it; the primary's
control-plane tasks stay with the API's loop.
"""

import asyncio
import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import purepythonmilter as ppm
from that_depends import container_context

from mailguardian.config import Settings
from mailguardian.logging import configure_logging
from mailguardian.models import Node
from mailguardian.runtime import CoreContainer
from mailguardian.scheduler import ensure_builtin_tasks, start_runner
from mailguardian.services import (
    fleet,
    ingestion,
    signal_defs,  # noqa: F401 — imports register the MVP signals (#238)
    signals,
)
from mailguardian.services.rspamd import (
    RspamdCheckResult,
    RspamdError,
)

logger = logging.getLogger(__name__)


@dataclass
class MilterMessageState:
    """Everything captured about the message in this SMTP transaction."""

    client_ip: str | None = None
    client_hostname: str | None = None
    helo: str | None = None
    sender: str | None = None
    recipients: list[str] = field(default_factory=list)
    headers: list[tuple[str, str]] = field(default_factory=list)
    body_chunks: list[bytes] = field(default_factory=list)
    queue_id: str | None = None


current_state: ContextVar[MilterMessageState | None] = ContextVar(
    "mg_milter_message", default=None
)


def assemble_raw(state: MilterMessageState) -> bytes:
    """Rebuild the RFC822 message from captured headers and body.

    Folded headers arrive as continuation events with an empty name.
    """
    lines: list[str] = []
    for name, text in state.headers:
        if name == "" and lines:
            lines[-1] += f"\r\n {text}"
        else:
            lines.append(f"{name}: {text}")
    header_blob = "\r\n".join(lines)
    if header_blob:
        header_blob += "\r\n"
    return header_blob.encode() + b"\r\n" + b"".join(state.body_chunks)


async def process_message(
    state: MilterMessageState,
    *,
    settings: Settings,
    rspamd_factory: Any,
    session_factory: Any,
    node_id: int | None = None,
) -> Any:
    """One end-of-message decision; returns a purepythonmilter response.

    Separated from the protocol layer so the decision path is testable
    without a socket. Rspamd is always consulted: it owns the Verdict,
    including the live allow/block maps it enforces itself. The client
    is created lazily and closed after use. ``node_id`` is this
    process's own node row (#240) — the message is registered as its
    mail.
    """
    raw = assemble_raw(state)

    result: RspamdCheckResult | None = None
    rspamd = rspamd_factory()
    try:
        result = await rspamd.check_v2(
            raw,
            sender=state.sender,
            recipients=state.recipients,
            client_ip=state.client_ip,
            helo=state.helo,
            queue_id=state.queue_id,
        )
    except RspamdError as exc:
        logger.error("Deferring message, Rspamd unavailable: %s", exc)
        return ppm.TempFailWithCode(
            primary_code=(4, 5, 1), text="Mail filter temporarily unavailable"
        )
    finally:
        await rspamd.aclose()
    if result.transient:
        logger.info(
            "Deferring message %s: Rspamd action %s",
            state.queue_id,
            result.action,
        )
        return ppm.TempFailWithCode(
            primary_code=(4, 5, 1), text="Greylisted, please retry"
        )

    async with session_factory() as session:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender=state.sender,
            recipients=state.recipients,
            client_ip=state.client_ip,
            client_hostname=state.client_hostname,
            headers=state.headers,
            raw=raw,
            result=result,
            queue_id=state.queue_id,
            node_id=node_id,
        )

        # The Signal Engine's in-line consult (#237): state loaded from
        # Postgres, signals evaluated, weight applied — additively and
        # upward only. Signals fail open: any error leaves Rspamd's
        # verdict standing; mail is never deferred because of them.
        outcome: signals.SignalOutcome | None = None
        if settings.signals_enabled:
            try:
                outcome = await signals.consult(
                    session,
                    message=message,
                    symbols=result.symbols,
                    raw=raw,
                    settings=settings,
                )
            except Exception:  # noqa: BLE001 — signals must never defer mail
                logger.exception(
                    "Signal consult failed for queue %s; applying Rspamd's verdict only",
                    state.queue_id,
                )

    verdict = message.verdict
    if verdict == "reject":
        return ppm.Reject()
    if verdict == "quarantine":
        # MailGuardian keeps the stored copy; Postfix discards the message.
        return ppm.DiscardMessage()
    if verdict == "add_header":
        score_text = f"{message.score}" if message.score is not None else "unknown"
        manipulations = [
            ppm.AppendHeader(
                headername="X-MailGuardian-Verdict", headertext="add_header"
            ),
            ppm.AppendHeader(headername="X-MailGuardian-Score", headertext=score_text),
        ]
        if outcome is not None and outcome.weight > 0:
            fired = ", ".join(
                sorted(
                    signal.name
                    for signal, result in outcome.results
                    if result.fired
                )
            )
            detail = f"weight +{outcome.weight:g}"
            if fired:
                detail += f" ({fired})"
            manipulations.append(
                ppm.AppendHeader(
                    headername="X-MailGuardian-Signals", headertext=detail
                )
            )
        return ppm.Continue(manipulations=manipulations)
    return ppm.Accept()


async def process_with_safety(
    state: MilterMessageState,
    *,
    settings: Settings,
    rspamd_factory: Any,
    session_factory: Any,
    node_id: int | None = None,
) -> Any:
    """process_message with the fail-closed wrapper the milter hook needs.

    Any internal error defers the message instead of accepting it
    unscanned.
    """
    try:
        return await process_message(
            state,
            settings=settings,
            rspamd_factory=rspamd_factory,
            session_factory=session_factory,
            node_id=node_id,
        )
    except Exception:
        logger.exception("Milter failed while processing message")
        return ppm.TempFailWithCode(
            primary_code=(4, 5, 1), text="Mail filter error, deferred"
        )


def build_milter(
    *,
    settings: Settings,
    rspamd_factory: Any,
    session_factory: Any,
    node_id: int | None = None,
) -> ppm.PurePythonMilter:
    """Wire the milter app; factories are injectable for tests."""

    async def on_connect(cmd: ppm.Connect) -> ppm.VerdictOrContinue:
        state = MilterMessageState()
        info = cmd.connection_info_args
        if isinstance(
            info, (ppm.ConnectionInfoArgsIPv4, ppm.ConnectionInfoArgsIPv6)
        ):
            state.client_ip = str(info.addr)
            state.client_hostname = info.hostname
        current_state.set(state)
        return ppm.Continue()

    async def on_helo(cmd: ppm.Helo) -> None:
        state = current_state.get()
        if state is not None:
            state.helo = cmd.hostname

    async def on_mail_from(cmd: ppm.MailFrom) -> None:
        state = current_state.get()
        if state is not None:
            state.sender = cmd.address

    async def on_rcpt_to(cmd: ppm.RcptTo) -> None:
        state = current_state.get()
        if state is not None:
            state.recipients.append(cmd.address)

    async def on_data(cmd: ppm.Data) -> None:
        state = current_state.get()
        if state is not None:
            state.queue_id = cmd.macros.get("i") or state.queue_id

    async def on_header(cmd: ppm.Header) -> None:
        state = current_state.get()
        if state is not None:
            state.headers.append((cmd.name, cmd.text))

    async def on_body_chunk(cmd: ppm.BodyChunk) -> ppm.VerdictOrContinue:
        state = current_state.get()
        if state is not None:
            state.body_chunks.append(cmd.data_raw)
        return ppm.Continue()

    async def on_end_of_message(cmd: ppm.EndOfMessage) -> Any:
        state = current_state.get()
        if state is None:
            return ppm.Accept()
        if cmd.macros.get("i"):
            state.queue_id = cmd.macros.get("i")
        return await process_with_safety(
            state,
            settings=settings,
            rspamd_factory=rspamd_factory,
            session_factory=session_factory,
            node_id=node_id,
        )

    async def on_abort(_cmd: ppm.Abort) -> None:
        current_state.set(None)

    return ppm.PurePythonMilter(
        name="mailguardian_milter",
        hook_on_connect=on_connect,
        hook_on_helo=on_helo,
        hook_on_mail_from=on_mail_from,
        hook_on_rcpt_to=on_rcpt_to,
        hook_on_data=on_data,
        hook_on_header=on_header,
        hook_on_body_chunk=on_body_chunk,
        hook_on_end_of_message=on_end_of_message,
        hook_on_abort=on_abort,
        can_add_headers=True,
    )


async def _resolve_own_node(settings: Settings) -> Node:
    """This process's own node row, in a scoped container context.

    A primary upserts its row; an agent must already be registered and
    enabled on the primary (#240) — the deliberate membership gate.
    """
    async with container_context(CoreContainer):
        session = await CoreContainer.db_session()
        return await fleet.ensure_own_node(session, settings)


async def _serve(settings: Settings) -> None:
    """Resolve the node, then serve the milter — one event loop."""
    node = await _resolve_own_node(settings)
    app = build_milter(
        settings=settings,
        rspamd_factory=CoreContainer.rspamd_client.resolve_sync,
        session_factory=CoreContainer.session_factory.resolve_sync(),
        node_id=node.id,
    )
    runner: asyncio.Task[None] | None = None
    if settings.node_role == "agent":
        # The agent hosts its own task loop (#240): heartbeat, command
        # poll and local log tails — there is no API process there to
        # own them, so this process also provisions its own task rows.
        # The primary's control-plane tasks stay with the API's loop.
        try:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                await ensure_builtin_tasks(session, node.id)
        except Exception:  # noqa: BLE001 — serve mail even when the DB is down
            logger.warning(
                "Could not provision node scheduler tasks", exc_info=True
            )
        logger.info(
            "Node %s (agent): hosting the node task runner",
            node.hostname,
        )
        runner = start_runner(settings.scheduler_tick_seconds, node.id)
    logger.info(
        "MailGuardian milter listening on %s:%s (Rspamd at %s, node %s)",
        settings.milter_host,
        settings.milter_port,
        settings.rspamd_url,
        node.hostname,
    )
    try:
        await app.start_server(host=settings.milter_host, port=settings.milter_port)
    finally:
        if runner is not None:
            runner.cancel()


def main() -> None:
    """Milter entry point: serve the configured socket.

    An agent that is not registered (or is disabled) on the primary
    refuses to serve with an actionable message — fleet membership is
    granted, never assumed (#240).
    """
    configure_logging()
    settings = CoreContainer.settings.resolve_sync()
    try:
        asyncio.run(_serve(settings))
    except fleet.NodeRegistrationError as exc:
        logger.error("Refusing to start: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
