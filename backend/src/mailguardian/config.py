"""Application settings loaded from environment variables / a ``.env`` file."""

from functools import lru_cache
from typing import Literal
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the MailGuardian backend.

    Values can be set via environment variables prefixed with ``MG_``
    (e.g. ``MG_DATABASE_SERVER``) or a ``.env`` file next to the backend.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="MG_",
        extra="ignore",
    )

    app_name: str = "MailGuardian"
    environment: str = "development"
    debug: bool = True

    # Unified logging (mailguardian/logging.py): one scheme for the API,
    # the milter and ``mgctl``. ``console`` mirrors uvicorn's own stdout
    # output; ``json`` emits one object per line for container ingestion
    # (the compose stack sets it in the image). ``log_level`` follows the
    # stdlib level names and gates the root logger.
    log_format: Literal["console", "json"] = "console"
    log_level: str = "INFO"
    # Make SQLAlchemy chatty (engine + pool at DEBUG) — independent of
    # ``debug``: without this the SQLAlchemy loggers stay at WARNING.
    db_debug: bool = False

    # PostgreSQL connection components, assembled into the SQLAlchemy URL.
    # Keeping them separate leaves room for other authentication means
    # later (certificates, IAM, sockets) without breaking configuration.
    database_server: str = "localhost"
    database_port: int = 5432
    database_user: str = "mailguardian"
    database_password: str = "mailguardian"
    database_name: str = "mailguardian"
    # Complete URL override; wins over the components above.
    database_url: str | None = None

    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    # First-run hardening (#241): when set (the bare-metal installer
    # generates one), POST /auth/bootstrap requires this token in
    # addition to there being no users yet. Leave unset for headless
    # `mgctl create-admin` or test/dev scaffolds.
    bootstrap_token: str | None = None

    # Sessions
    session_ttl_minutes: int = 60 * 24 * 7  # 7 days

    # Brute-force protection: deny an IP this many failed sign-ins
    # (auth.login_failed / mfa_failed / passkey_login_failed audit
    # entries) within the lockout window. 0 disables the lockout.
    auth_max_failed_attempts: int = 10
    auth_lockout_minutes: int = 15

    # TOTP
    totp_issuer: str = "MailGuardian"

    # Passkeys (WebAuthn) relying party
    rp_id: str = "localhost"
    rp_origin: str = "http://localhost:3000"

    # Rspamd (GLOSSARY: the engine owning the Verdict)
    rspamd_url: str = "http://localhost:11333"
    # The controller worker: /symbols, /actions, /stat, /learnspam, /learnham.
    rspamd_controller_url: str = "http://localhost:11334"
    rspamd_password: str | None = None

    # Redis: shared with Rspamd (Bayes, history) and the live policy maps
    # the backend renders from the allow/block lists.
    redis_url: str = "redis://localhost:6379/0"

    # Live policy maps: every list mutation renders into Redis; a
    # scheduler job re-renders periodically as a self-heal.
    policy_sync_enabled: bool = True
    policy_sync_interval_seconds: int = 300

    # Message storage: the milter writes every registered message as an
    # EML file (and always keeps quarantined copies).
    message_store_dir: str = "var/messages"
    store_messages: bool = True

    # Mail injection for release/resend via Postfix
    sendmail_path: str = "/usr/sbin/sendmail"

    # The inline milter (Postfix talks to this socket)
    milter_host: str = "127.0.0.1"
    milter_port: int = 9000

    # Fleet topology (#240): which role this process plays. The primary
    # owns the console, the control-plane scheduler tasks and the
    # database; an agent is the same binary scoped to its own node —
    # milter, heartbeat, command poll, local log ingestion — reporting
    # through the shared database (the scheduler is the bus). An agent
    # refuses to start until its node row exists on the primary and is
    # enabled, so fleet membership stays a deliberate act.
    node_role: Literal["primary", "agent"] = "primary"
    # This node's hostname as the fleet knows it; empty means the
    # machine's own hostname.
    node_name: str = ""
    # The node.heartbeat task reports services, queue, disk and load
    # on this cadence; last_seen_at drives the console and the
    # offline check.
    node_heartbeat_interval_seconds: int = 60
    # How often the node.dispatch task polls for commands the primary
    # has queued for this node.
    node_dispatch_interval_seconds: int = 15
    # A node silent longer than this counts as offline (#261's
    # node.offline class: a ~5-minute grace, then the notice).
    node_offline_after_seconds: int = 300
    # How often the primary's fleet.checks task evaluates node stamps
    # and raises offline/recovered notices.
    fleet_checks_interval_seconds: int = 60

    # Log ingestion sources (scheduler jobs read these)
    postfix_log_path: str | None = None
    rspamd_log_path: str | None = None

    # System probes (Dashboard): host-side command paths. The defaults
    # match Debian/Ubuntu/AlmaLinux bare-metal installs.
    systemctl_path: str = "systemctl"
    postconf_path: str = "/usr/sbin/postconf"
    postqueue_path: str = "/usr/sbin/postqueue"
    postsuper_path: str = "/usr/sbin/postsuper"
    clamscan_path: str = "clamscan"

    # GeoIP enrichment (#235): optional and fully local. The MaxMind
    # GeoLite2 Country database is fetched on a schedule (or on demand
    # via `mgctl geoip-update`) and read from disk — lookups never
    # touch the network. No license key, no feature.
    geoip_enabled: bool = False
    geoip_license_key: str | None = None
    geoip_db_path: str = "var/geoip/GeoLite2-Country.mmdb"
    geoip_update_interval_seconds: int = 7 * 24 * 3600  # GeoLite2 refreshes weekly

    # Signal Engine (GLOSSARY: Signal, Quarantine Weight). Signals are
    # additive-only: they add quarantine weight on top of Rspamd's
    # verdict — never deliver or reject on their own. The signals.run
    # job maintains the consult state; the milter consults it in-line.
    signals_enabled: bool = True
    # Cap on one message's total quarantine weight.
    signals_max_weight: float = 3.0
    signals_run_interval_seconds: int = 60
    # Sender trust rows quiet longer than this are pruned (0 keeps all).
    signals_trust_retention_days: int = 365

    # Outbound notifications (#262): one transport layer for every mail
    # MailGuardian sends itself. The default is the local Postfix handoff
    # (the stack this appliance already runs); plain smtplib covers any
    # SMTP relay or provider endpoint; SendGrid is offered only when its
    # Python SDK is importable; the webhook is a mail-independent channel
    # for critical alerts. Nothing sends until a notification class also
    # has a transport and a recipient configured (#261).
    notify_transport: Literal["local", "smtp", "sendgrid", "webhook"] = "local"
    # The From address for every notification; may carry a display name
    # ("MailGuardian <mail@example.org>"). Empty means "not configured".
    notify_from: str = ""
    notify_reply_to: str | None = None
    # Shared timeout (seconds) for SMTP and webhook deliveries.
    notify_timeout_seconds: float = 10.0
    # Plain SMTP transport.
    notify_smtp_host: str | None = None
    notify_smtp_port: int = 587
    notify_smtp_security: Literal["none", "starttls", "ssl"] = "starttls"
    notify_smtp_username: str | None = None
    notify_smtp_password: str | None = None
    # SendGrid API transport: the key alone is not enough — the optional
    # `sendgrid` extra must be installed before the transport is offered.
    notify_sendgrid_api_key: str | None = None
    # Webhook transport: a signed JSON POST, independent of the local
    # mail stack. The secret is optional but recommended.
    notify_webhook_url: str | None = None
    notify_webhook_secret: str | None = None

    # Notification catalogue & opt-in policy (#261): security notices
    # are always on — there is no switch, on purpose; monitoring mail
    # is toggleable and defaults on; the digest is the one opt-in
    # class, off until an admin enables it (#269). Every class stays
    # silent until both a class and a delivery transport with a
    # recipient are configured.
    notify_system_alerts_enabled: bool = True
    notify_node_offline_enabled: bool = True
    notify_digest_enabled: bool = False
    # Where system-level notifications go when the global-admin users'
    # own addresses are not the right destination (a role mailbox such
    # as admins@example.org). Empty — the default — resolves to every
    # global admin user at send time.
    notify_admin_recipients: list[str] = []
    # The console's base URL as notification recipients see it (#263):
    # every link in every notification is built from this. Set it to
    # the address the console is served from — links point into the
    # authenticated console, and sign-in returns the visitor to the
    # target page (#252).
    notify_console_url: str = "http://localhost:3000"
    # Outbox & delivery log (#264): the notifications.drain job sends
    # pending rows through the transport with retries and backoff. The
    # batch size is the rate limit — sends per drain run; a transport
    # outage retries each row this many times with linear backoff
    # (attempts × backoff seconds) before the row fails terminally and
    # the reason lands in the delivery log.
    notify_outbox_batch: int = 50
    notify_retry_attempts: int = 5
    notify_retry_backoff_seconds: int = 300
    # System alert engine (#267): the system.checks job probes services,
    # queue, disk and database on this cadence; a confirmed problem
    # alerts once, reminds on this interval, and recovers once. Checks
    # need two consecutive failing (or passing) evaluations before a
    # state change counts, so flapping never alerts. Thresholds:
    # queue entries, oldest queue entry age, disk usage percent.
    notify_alert_interval_seconds: int = 60
    notify_alert_reminder_hours: int = 4
    notify_alert_queue_depth: int = 200
    notify_alert_queue_age_minutes: int = 60
    notify_alert_disk_percent: int = 90
    # A second transport for critical alerts (#262/#267): when set,
    # critical checks (the database) send directly through this
    # transport instead of the outbox — reachable even when the
    # database the alert is about is down. Webhook is the intended
    # value; unset means critical alerts ride the outbox like the rest.
    notify_critical_transport: Literal["local", "smtp", "sendgrid", "webhook"] | None = None
    # Quarantine retention & cleanup (#268): the quarantine.cleanup job
    # runs on this cadence, deleting held messages past retention
    # (global value in the instance configuration, per-domain override
    # on the domain policy; 0 keeps held mail forever). Both live in
    # the database, so changes apply without a restart.
    quarantine_cleanup_interval_seconds: int = 3600
    # The digest sweep (#269): how often the quarantine.digest job
    # looks for due digests. A user's digest is due when their period
    # (daily or weekly, resolved from their preference, their domain's
    # override or the instance default — all in the database) has
    # elapsed; nothing sends while MG_NOTIFY_DIGEST_ENABLED is off.
    notify_digest_interval_seconds: int = 3600

    # Scheduler
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30

    # CLI companion (`mgctl`): optional overrides for the saved profile.
    # The CLI stores its server URL and bearer token in a config file
    # (default ~/.config/mailguardian/cli.toml); these variables win over
    # the file and suit CI/automation without a login step.
    cli_url: str | None = None
    cli_token: str | None = None
    cli_config_file: str | None = None

    @property
    def sqlalchemy_url(self) -> str:
        """The SQLAlchemy URL: the explicit override, or assembled components.

        User and password are URL-quoted, so credentials may contain any
        character. ``database_server`` may be a bare host, ``host:port``
        or a bracketed IPv6 address.
        """
        if self.database_url:
            return self.database_url
        auth = f"{quote_plus(self.database_user)}:{quote_plus(self.database_password)}"
        server = self.database_server
        if server.startswith("["):
            # Bracketed IPv6: append the port unless one is already given.
            if "]" in server and not server.split("]", 1)[1].startswith(":"):
                server = f"{server}:{self.database_port}"
        elif ":" not in server:
            server = f"{server}:{self.database_port}"
        return f"postgresql+psycopg://{auth}@{server}/{self.database_name}"


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance for the process."""
    return Settings()
