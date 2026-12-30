"""Setup wizard and versioned configuration tests (#241)."""

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.api.v1 import auth as auth_module
from mailguardian.api.v1 import setup as setup_api
from mailguardian.config import Settings
from mailguardian.models import AuditLog, InstanceConfig
from mailguardian.services import instance_config

API = "/api/v1/setup"
AUTH = "/api/v1/auth"
PASSWORD = "correct horse battery staple"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def bootstrap(client: TestClient, **extra: Any) -> Any:
    return client.post(
        f"{AUTH}/bootstrap",
        json={
            "email": "root@example.org",
            "password": PASSWORD,
            "name": "Root",
            **extra,
        },
    )


def admin_headers(client: TestClient) -> dict[str, str]:
    response = bootstrap(client)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_setup_status_reports_fresh_install(client: TestClient) -> None:
    response = client.get(f"{API}/status")
    assert response.status_code == 200
    body = response.json()
    assert body["needs_bootstrap"] is True
    assert body["requires_bootstrap_token"] is False
    assert body["setup_completed"] is False
    assert body["config_version"] == instance_config.CURRENT_CONFIG_VERSION
    assert body["defaults"] == {
        "signals_enabled": True,
        "geoip_enabled": False,
        "outbound_enabled": False,
    }


def test_setup_complete_persists_versioned_config(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    headers = admin_headers(client)

    response = client.post(
        f"{API}/complete",
        headers=headers,
        json={
            "defaults": {
                "signals_enabled": True,
                "geoip_enabled": False,
                "outbound_enabled": True,
            }
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["setup_completed"] is True
    assert body["needs_bootstrap"] is False
    assert body["setup_completed_at"] is not None

    again = client.post(f"{API}/complete", headers=headers, json={})
    assert again.status_code == 409

    async def inspect(session: AsyncSession) -> tuple[dict[str, Any], list[str]]:
        config = (
            await session.exec(select(InstanceConfig))
        ).one()
        actions = (
            await session.exec(
                select(AuditLog.action).where(AuditLog.action == "setup.complete")
            )
        ).all()
        return config.values, list(actions)

    values, actions = run_db(inspect)
    assert values == {
        "signals_enabled": True,
        "geoip_enabled": False,
        "outbound_enabled": True,
        "quarantine_retention_days": 7,
        "digest_frequency": "daily",
    }
    assert actions == ["setup.complete"]


def test_setup_complete_requires_admin(client: TestClient) -> None:
    response = client.post(f"{API}/complete", json={})
    assert response.status_code == 401


def test_bootstrap_token_required_when_configured(
    client: TestClient, monkeypatch: Any
) -> None:
    settings = Settings(_env_file=None, bootstrap_token="one-time-token")
    monkeypatch.setattr(auth_module, "get_settings", lambda: settings)
    monkeypatch.setattr(setup_api, "get_settings", lambda: settings)

    status = client.get(f"{API}/status")
    assert status.json()["requires_bootstrap_token"] is True

    missing = bootstrap(client)
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "bootstrap_token_invalid"

    wrong = bootstrap(client, bootstrap_token="nope")
    assert wrong.status_code == 403

    good = bootstrap(client, bootstrap_token="one-time-token")
    assert good.status_code == 201

    # The users-exist lock stays as the second gate.
    second = bootstrap(client, bootstrap_token="one-time-token")
    assert second.status_code == 403


def test_upgrade_config_fills_missing_defaults(
    run_db: Callable[[SessionFn], Any]
) -> None:
    async def seed_and_upgrade(session: AsyncSession) -> tuple[int, dict[str, Any]]:
        session.add(
            InstanceConfig(
                id=1,
                version=0,
                values={"signals_enabled": False, "outbound_enabled": True},
            )
        )
        await session.flush()
        config = await instance_config.upgrade_config(session)
        return config.version, config.values

    version, values = run_db(seed_and_upgrade)
    assert version == instance_config.CURRENT_CONFIG_VERSION
    assert values == {
        "signals_enabled": False,
        "geoip_enabled": False,
        "outbound_enabled": True,
        # The v1 → v2 (#268) and v2 → v3 (#269) steps fill quarantine
        # retention and the digest's default frequency without touching
        # the operator's existing choices.
        "quarantine_retention_days": 7,
        "digest_frequency": "daily",
    }
