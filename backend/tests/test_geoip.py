"""GeoIP enrichment tests (#235): the service with fakes, and the API
surfaces it feeds. The reader and the download transport are replaced —
no test talks to MaxMind, and no test needs a real mmdb file."""

import asyncio
import io
import tarfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import Message, SchedulerTask
from mailguardian.runtime import CoreContainer
from mailguardian.scheduler import ensure_builtin_tasks, handlers, run_due_tasks
from mailguardian.services.geoip import GeoIPService
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

GB_IP = "81.2.69.160"  # a real public address (MaxMind's GB example)
US_IP = "8.8.8.8"


class FakeReader:
    """A dict-backed stand-in for maxminddb's reader."""

    def __init__(self, records: dict[str, dict]) -> None:
        self.records = records
        self.closed = False

    def get(self, ip: str) -> dict | None:
        return self.records.get(ip)

    def close(self) -> None:
        self.closed = True


def _record(country: str) -> dict:
    return {"country": {"iso_code": country}}


def _enable(
    service: GeoIPService, monkeypatch: pytest.MonkeyPatch, records: dict
) -> FakeReader:
    """Turn a service on against a fake reader over a real (dummy) file."""
    service._db_path.parent.mkdir(parents=True, exist_ok=True)
    service._db_path.write_bytes(b"not-a-real-mmdb")
    reader = FakeReader(records)
    monkeypatch.setattr(
        "mailguardian.services.geoip.maxminddb.open_database", lambda _path: reader
    )
    return reader


# --- the service -----------------------------------------------------------


def test_country_requires_the_feature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=False)
    _enable(service, monkeypatch, {GB_IP: _record("GB")})
    assert service.country(GB_IP) is None


def test_country_requires_a_database(tmp_path: Path) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    assert service.available is False
    assert service.country(GB_IP) is None


def test_country_resolves_public_addresses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    _enable(service, monkeypatch, {GB_IP: _record("GB"), US_IP: _record("US")})
    assert service.country(GB_IP) == "GB"
    assert service.country(US_IP) == "US"


def test_country_skips_unusable_addresses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    _enable(
        service, monkeypatch, {"10.0.0.1": _record("US"), "127.0.0.1": _record("US")}
    )
    assert service.country("10.0.0.1") is None  # private
    assert service.country("127.0.0.1") is None  # loopback
    assert service.country("not-an-ip") is None  # malformed
    assert service.country("") is None
    assert service.country(None) is None
    assert service.country("1.2.3.4") is None  # not in the database


def test_reload_drops_the_cached_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    reader = _enable(service, monkeypatch, {GB_IP: _record("GB")})
    assert service.country(GB_IP) == "GB"
    assert service.reload() is True
    assert reader.closed is True
    # A fresh reader answers the next lookup.
    fresh = FakeReader({GB_IP: _record("XX")})
    monkeypatch.setattr(
        "mailguardian.services.geoip.maxminddb.open_database", lambda _path: fresh
    )
    assert service.country(GB_IP) == "XX"


def _archive_bytes() -> bytes:
    """A GeoLite2-shaped tar.gz holding one dummy .mmdb member."""
    member = tarfile.TarInfo("GeoLite2-Country_20261225/GeoLite2-Country.mmdb")
    member.size = 8
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.addfile(member, io.BytesIO(b"mmdbdata"))
    return buffer.getvalue()


def test_download_swaps_the_database_in(tmp_path: Path) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=_archive_bytes())
    )
    service = GeoIPService(
        tmp_path / "geo" / "geo.mmdb",
        enabled=True,
        license_key="secret",
        client=httpx.AsyncClient(transport=transport),
    )

    path = asyncio.run(service.download())
    assert path == service._db_path
    assert path.read_bytes() == b"mmdbdata"
    # Nothing staged or temporary survives the swap.
    assert list(path.parent.iterdir()) == [path]


def test_download_requires_a_license_key(tmp_path: Path) -> None:
    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    with pytest.raises(RuntimeError, match="MG_GEOIP_LICENSE_KEY"):
        asyncio.run(service.download())
    assert not service._db_path.exists()


# --- the API surfaces ------------------------------------------------------


def seed_geo_messages(run_db: Callable[[SessionFn], Any]) -> None:
    """Four messages: two from GB, one from US, one private sender."""

    async def seed(session: AsyncSession) -> None:
        session.add(Message(client_ip=GB_IP, verdict="deliver"))
        session.add(Message(client_ip=GB_IP, verdict="quarantine"))
        session.add(Message(client_ip=US_IP, verdict="deliver"))
        session.add(Message(client_ip="10.0.0.9", verdict="deliver"))

    run_db(seed)


def test_countries_and_message_fields_stay_quiet_without_geoip(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    seed_geo_messages(run_db)

    assert client.get(f"{API}/stats/countries", headers=headers).json() == []
    items = client.get(f"{API}/messages", headers=headers).json()["items"]
    assert all(item["client_country"] is None for item in items)


def test_countries_and_message_fields_with_geoip(
    client: TestClient,
    run_db: Callable[[SessionFn], Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    seed_geo_messages(run_db)

    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    _enable(
        service,
        monkeypatch,
        {GB_IP: _record("GB"), US_IP: _record("US"), "10.0.0.9": _record("US")},
    )
    client.app.dependency_overrides[CoreContainer.geoip_service] = lambda: service
    try:
        countries = client.get(f"{API}/stats/countries", headers=headers).json()
        assert countries == [
            {"country": "GB", "count": 2},
            {"country": "US", "count": 1},
        ]

        items = client.get(f"{API}/messages", headers=headers).json()["items"]
        by_ip = {item["client_ip"]: item["client_country"] for item in items}
        assert by_ip[GB_IP] == "GB"
        assert by_ip[US_IP] == "US"
        assert by_ip["10.0.0.9"] is None  # private senders have no country
    finally:
        client.app.dependency_overrides.pop(CoreContainer.geoip_service, None)


# --- the scheduler task ----------------------------------------------------


def _task_names(run_db: Callable[[SessionFn], Any]) -> list[str]:
    """The scheduler task names after a round of ensure_builtin_tasks."""

    async def task_names(session: AsyncSession) -> list[str]:
        await ensure_builtin_tasks(session)
        rows = (await session.exec(select(SchedulerTask))).all()
        return [task.name for task in rows]

    return run_db(task_names)


def test_builtin_task_created_only_when_configured(
    run_db: Callable[[SessionFn], Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "mailguardian.scheduler.get_settings",
        lambda: Settings(geoip_enabled=False, geoip_license_key="key"),
    )
    assert "geoip.update" not in _task_names(run_db)

    monkeypatch.setattr(
        "mailguardian.scheduler.get_settings",
        lambda: Settings(geoip_enabled=True, geoip_license_key="key"),
    )
    assert "geoip.update" in _task_names(run_db)


def test_geoip_update_task_refreshes_and_records(
    run_db: Callable[[SessionFn], Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert "geoip.update" in handlers  # the task has a handler

    fake_service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)

    class FakeContainer:
        @staticmethod
        async def geoip_service() -> GeoIPService:
            return fake_service

    monkeypatch.setattr("mailguardian.scheduler.CoreContainer", FakeContainer)

    async def _download(self: GeoIPService) -> Path:
        return self._db_path

    monkeypatch.setattr(GeoIPService, "download", _download)

    async def drive_task(session: AsyncSession) -> dict[str, Any]:
        task = SchedulerTask(name="geoip.update", interval_seconds=1, payload={})
        session.add(task)
        await session.commit()
        await run_due_tasks(session)
        refreshed = (
            await session.exec(
                select(SchedulerTask).where(SchedulerTask.name == "geoip.update")
            )
        ).first()
        assert refreshed is not None
        return dict(refreshed.payload)

    payload = run_db(drive_task)
    assert payload["db_path"] == str(tmp_path / "geo.mmdb")
    assert payload["last_download"]
