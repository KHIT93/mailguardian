"""Received header parsing and relay-path classification (#260).

RFC 5321 §4.4 describes a Received header as roughly::

    from HELO (rdns [ip]) by host with protocol id id for <rcpt>; date

Real mail is messier than the grammar: IPv6 and ``IPv6:``-prefixed
literals, the connecting IP buried in comments or parenthesized forward
chains, missing rDNS, malformed entries and HELO names that lie. This
module parses one header into a best-effort hop without ever raising.

Ordering and the originating-IP heuristic:

- Each relay prepends its Received header, so the header list as
  captured is newest-first. :func:`parse_received_chain` reverses it to
  chronological order (origin → gateway), which is how hops are stored
  and shown.
- An IP is **public** when it is globally routable (``ipaddress``
  ``is_global``, multicast excluded). RFC 1918, loopback, link-local,
  documentation, CGNAT and similar ranges are **internal** hops.
- The **originating IP** is the first public hop in that origin-first
  order (the earliest public hop in the message's history). Caveat:
  Received headers are unauthenticated. The earliest entries are
  written by the sender's side and can be forged, so the originating IP
  is a hint, not proof.
"""

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

# RFC 5321 clause introducers, in the order they normally appear. Only
# depth-zero occurrences are real clause boundaries.
_CLAUSE_KEYWORDS = ("from", "by", "with", "id", "for")

# Bracketed literals, including Postfix's [IPv6:2001:db8::1] form.
_BRACKET_RE = re.compile(r"\[([^\[\]]+)\]")
# Bare tokens inside comments / after the from host: IPv4, IPv6 and
# hostnames; punctuation around them is stripped before parsing.
_TOKEN_RE = re.compile(r"[^\s()\[\]<>,;]+")
# A token that only consists of digits and dots is an IPv4 candidate;
# hostnames need at least one letter.
_HOSTNAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_NON_HOST_TOKENS = {
    "unknown",
    "helo",
    "ehlo",
    "rdns",
    "forged",
    "may",
    "be",
}


@dataclass
class ReceivedHop:
    """One parsed Received header, ready for persistence."""

    from_host: str | None = None
    rdns: str | None = None
    ip: str | None = None
    is_public: bool = False
    by_host: str | None = None
    timestamp: datetime | None = None


def _is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Globally routable unicast addresses only."""
    return address.is_global and not address.is_multicast


def is_public_ip(value: str | None) -> bool:
    """Whether a string is a globally routable IP address."""
    if not value:
        return False
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return _is_public_address(address)


def _parse_ip_candidate(raw: str) -> tuple[str, bool] | None:
    """Normalize an IP literal; returns (canonical text, is_public)."""
    candidate = raw.strip().strip("\"'")
    if candidate.lower().startswith("ipv6:"):
        candidate = candidate[5:]
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    # ::ffff:81.2.69.160 is an IPv4 address in IPv6 clothing for our
    # purposes; normalize it so GeoIP and display treat it as IPv4.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address), _is_public_address(address)


def _find_ips(text: str) -> list[tuple[str, bool, int, int]]:
    """Find IP literals in text, in order, with their character spans."""
    found: list[tuple[str, bool, int, int]] = []
    bracket_spans: list[tuple[int, int]] = []

    for match in _BRACKET_RE.finditer(text):
        bracket_spans.append((match.start(), match.end()))
        parsed = _parse_ip_candidate(match.group(1))
        if parsed is not None:
            found.append((parsed[0], parsed[1], match.start(), match.end()))

    for match in _TOKEN_RE.finditer(text):
        start, end = match.span()
        if any(start >= b_start and end <= b_end for b_start, b_end in bracket_spans):
            continue
        token = match.group(0)
        parsed = _parse_ip_candidate(token)
        if parsed is None and token.endswith("."):
            parsed = _parse_ip_candidate(token.rstrip("."))
        if parsed is not None:
            found.append((parsed[0], parsed[1], start, end))

    found.sort(key=lambda item: item[2])
    return found


def _top_level_keywords(text: str) -> list[tuple[str, int, int]]:
    """Find clause keywords outside parentheses and brackets."""
    keywords: list[tuple[str, int, int]] = []
    depth = 0
    i = 0
    length = len(text)
    while i < length:
        char = text[i]
        if char in "([":
            depth += 1
            i += 1
        elif char in ")]":
            depth = max(0, depth - 1)
            i += 1
        elif depth == 0 and char.isalpha():
            j = i
            while j < length and text[j].isalpha():
                j += 1
            word = text[i:j].lower()
            before = text[i - 1] if i > 0 else " "
            after = text[j] if j < length else " "
            boundary_before = not (before.isalnum() or before in "_.-")
            boundary_after = not (after.isalnum() or after in "_.-")
            if word in _CLAUSE_KEYWORDS and boundary_before and boundary_after:
                keywords.append((word, i, j))
            i = j
        else:
            i += 1
    return keywords


def _clause(
    text: str, keywords: list[tuple[str, int, int]], name: str
) -> tuple[str, int] | None:
    """Slice the clause introduced by ``name``; returns (clause, start)."""
    for index, (word, _start, end) in enumerate(keywords):
        if word != name:
            continue
        next_start = (
            keywords[index + 1][1] if index + 1 < len(keywords) else len(text)
        )
        return text[end:next_start].strip(), _start
    return None


def _first_token(clause: str | None) -> str | None:
    """The first top-level token of a clause, skipping parenthesized comments."""
    if not clause:
        return None
    text = clause.lstrip()
    if not text or text.startswith("("):
        return None
    if text.startswith("["):
        match = _BRACKET_RE.match(text)
        if match is not None:
            return match.group(0)
    match = re.match(r"[^\s(\[]+", text)
    if match is None:
        return None
    return match.group(0).rstrip(".,;:")


def _clean_host(raw: str | None) -> str | None:
    """Normalize a claimed host name; None when it is an IP or junk."""
    if not raw:
        return None
    value = raw.strip().strip("\"'[](),;<>")
    if not value:
        return None
    if _parse_ip_candidate(value) is not None:
        return None
    if not _HOSTNAME_RE.fullmatch(value):
        return None
    return value.lower()


def _hidden_rdns(text: str, ip_start: int) -> str | None:
    """The claimed host immediately before the IP inside its comment."""
    before = text[:ip_start].rstrip()
    if not before or before.endswith(("(", "[")):
        return None
    token = re.split(r"[\s(]+", before)[-1].strip("\"'[](),;<>")
    if not token:
        return None
    lowered = token.lower()
    for prefix in ("helo=", "ehlo="):
        if lowered.startswith(prefix):
            token = token[len(prefix) :]
            lowered = token.lower()
            break
    if lowered in _NON_HOST_TOKENS:
        return None
    if any(char.isalpha() for char in token) and _HOSTNAME_RE.fullmatch(token):
        return token.lower()
    return None


def _parse_date(raw: str | None) -> datetime | None:
    """Parse the RFC 5322 date after the final semicolon, as UTC."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_received_header(value: str) -> ReceivedHop:
    """Parse one Received header value into a best-effort hop.

    Never raises: a malformed header yields a hop with the fields that
    could be recovered (often none). The raw header is still stored in
    the message's headers list, so nothing is lost.
    """
    text = re.sub(r"\s+", " ", value or "").strip()
    if text.lower().startswith("received:"):
        text = text[len("received:") :].strip()
    if not text:
        return ReceivedHop()

    main, date_part = text, None
    if ";" in text:
        main, date_part = text.rsplit(";", 1)
    timestamp = _parse_date(date_part)

    keywords = _top_level_keywords(main)
    from_clause_info = _clause(main, keywords, "from")
    by_clause_info = _clause(main, keywords, "by")
    from_clause = from_clause_info[0] if from_clause_info else None

    from_host = _clean_host(_first_token(from_clause))
    by_host = _clean_host(_first_token(by_clause_info[0] if by_clause_info else None))
    if by_host is None:
        # ``by`` occasionally carries an address literal; keep it visible
        # as the receiver label rather than dropping the clause entirely.
        raw_by = _first_token(by_clause_info[0] if by_clause_info else None)
        if raw_by:
            parsed_by = _parse_ip_candidate(raw_by)
            by_host = parsed_by[0] if parsed_by else None

    # The hop IP lives in the from clause (atomically after ``from`` or in
    # one of its parenthesized comments). If there is no ``from`` clause,
    # accept an IP in the portion before ``by``.
    ip_scope: str | None = from_clause
    if ip_scope is None and by_clause_info is not None:
        ip_scope = main[: by_clause_info[1]]
    ips = _find_ips(ip_scope) if ip_scope else []
    ip: str | None = None
    is_public = False
    if ips:
        ip, is_public, ip_start, _ip_end = ips[0]
        if from_clause is not None:
            rdns = _hidden_rdns(from_clause, ip_start)
        else:
            rdns = None
    else:
        rdns = None

    return ReceivedHop(
        from_host=from_host,
        rdns=rdns,
        ip=ip,
        is_public=is_public,
        by_host=by_host,
        timestamp=timestamp,
    )


def parse_received_chain(values: Iterable[str]) -> list[ReceivedHop]:
    """Parse Received header values (newest-first) into origin-first hops."""
    return [parse_received_header(value) for value in reversed(list(values))]
