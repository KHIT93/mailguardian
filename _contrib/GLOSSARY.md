# MailGuardian

Domain language for MailGuardian, the self-hosted mail-gateway control plane
for Postfix + Rspamd. For developers and AI agents: read before naming
anything in code, documentation, or issues. Terms are opinionated — when a
synonym exists, one word wins and the others go under _Avoid_.

## Mail flow

**Message**:
An email registered by MailGuardian, with its envelope, headers and scan
results captured in the database.
_Avoid_: mail item, email record

**Milter**:
The SMTP-time hook where Postfix hands each message to Rspamd and
MailGuardian; the single decision point before delivery.
_Avoid_: filter hook, scanner hook

**Verdict**:
Rspamd's disposition for a message: reject, add-header, quarantine or
deliver. Rspamd owns the verdict; the Signal Engine only adjusts it.
_Avoid_: decision, judgment

**Quarantine**:
A stored copy of a message that was not delivered; it leaves quarantine only
through an explicit release.
_Avoid_: holding area, jail

**Release**:
Delivering a quarantined message after a re-scan.
_Avoid_: unblock, restore

**Stored Message**:
A copy of a registered message kept as an EML file under the message
store; quarantined messages are always stored.
_Avoid_: archive, saved copy

**Re-scan**:
Running Rspamd over a message again at release time, so the verdict can
differ from the original one.
_Avoid_: recheck

**Transport Log**:
The Postfix-side record of relay attempts for a message.
_Avoid_: mail log, delivery log (those name the ingestion sources)

**Relay Path**:
The parsed `Received` header chain of a message, shown origin-first with
each hop's claimed host, IP, public/internal classification, timestamp and
(when GeoIP is on) country. The originating IP is the first public hop — a
hint, not proof, because `Received` headers are unauthenticated and can be
forged.
_Avoid_: hop list, route trace

**Resend**:
Re-injecting a stored message into the mail flow when delivery never
happened.
_Avoid_: requeue, retry

## Scoring

**Symbol**:
A named Rspamd rule result that contributes to a message's score.
_Avoid_: rule, test (SpamAssassin-era words)

**Metric**:
The named Rspamd scoring policy — thresholds and actions — that symbols
contribute to.
_Avoid_: policy (a Domain's policy is the per-domain tuning, see below)

**Scan Report**:
The persisted, engine-agnostic record of symbols and scores for one message
from one scanning engine.
_Avoid_: spam report, MCP report (legacy table names)

**RBL**:
A public real-time block list queried for a connecting IP or domain.
_Avoid_: DNSBL (prefer one family of words)

**Learn**:
Teaching Rspamd's Bayes classifier from a message that it is spam or ham.
_Avoid_: train

**False Negative**:
A spam message that was delivered; marking it as spam is the learn path.
_Avoid_: miss

**False Positive**:
A ham message that was quarantined; marking it as ham is the learn path.
_Avoid_: false block

## Policy

**Allow List**:
Senders, hosts or domains whose mail is exempt from blocking.
_Avoid_: whitelist

**Block List**:
Senders, hosts or domains whose mail is always blocked.
_Avoid_: blacklist

**Domain**:
A mail domain MailGuardian processes inbound/outbound mail for.
_Avoid_: hostname, site

**Domain Policy**:
Per-domain tuning of metric thresholds and list behavior.
_Avoid_: settings, configuration (too generic)

**Threshold**:
The score boundary within a metric that separates two verdicts.
_Avoid_: cutoff, limit

## Architecture

**Node**:
A server in the MailGuardian fleet running part or all of the mail core.
_Avoid_: host, scanner host, mailscanner host

**Primary**:
The node running the console and owning the database; agents report to it.
_Avoid_: master, server

**Agent**:
A thin node reporting metadata to the primary and executing dispatched
commands.
_Avoid_: minion, worker

**Signal**:
A local, explainable behavioral observation about a sender or message —
for example first-contact, volume/timing anomaly, auth-conflict — carrying a
score contribution and a human-readable explanation.
_Avoid_: rule (that is a Symbol), heuristic, filter

**Signal Engine**:
The scheduler-driven set of signals that adjusts quarantine weight,
annotations and thresholds on top of Rspamd's verdict.
_Avoid_: filter engine, scanner

**Quarantine Weight**:
The additive score adjustment the Signal Engine applies to a message's
quarantine decision.
_Avoid_: penalty, boost

## Operations

**Audit Log**:
The record of security-relevant actions: releases, learns, policy changes,
sign-ins and failed sign-in attempts.
_Avoid_: activity log

**Dashboard**:
The admin view of system health: service status, versions, queues, load and
processing statistics.
_Avoid_: status page, monitor
