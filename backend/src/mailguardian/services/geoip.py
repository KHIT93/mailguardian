"""GeoIP enrichment (#235): where mail came from, looked up locally.

The MaxMind GeoLite2 Country database is downloaded on demand or by the
``geoip.update`` scheduler task and read from disk; lookups themselves
never touch the network (GLOSSARY: client_ip → country). The feature is
opt-in: without ``MG_GEOIP_ENABLED`` and a database file the service
resolves nothing and the console shows no country anywhere.
"""

import ipaddress
import logging
import os
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import httpx
import maxminddb

logger = logging.getLogger(__name__)

GEOLITE_URL = "https://geolite.info/geoip/databases/GeoLite2-Country/download"
GEOLITE_EDITION = "GeoLite2-Country"


class GeoIPService:
    """Local country lookups backed by one mmdb file on disk.

    The reader opens lazily and stays open; ``reload`` drops it after a
    database refresh so the next lookup picks up the new file. Lookups
    are microsecond mmap reads, safe to call inline from request paths.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        enabled: bool = False,
        license_key: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        self._enabled = enabled
        self._license_key = license_key
        self._reader: Any = None
        # An injected client (tests) replaces the download transport.
        self._client = client

    @property
    def enabled(self) -> bool:
        """Whether the operator turned the feature on."""
        return self._enabled

    @property
    def available(self) -> bool:
        """Whether a database file is present to answer lookups."""
        return self._db_path.is_file()

    def country(self, ip: str | None) -> str | None:
        """The ISO 3166 country code for an IP, or None.

        None covers every case that is not a public, known address:
        feature off, no database, missing/malformed/private IP, or an
        address the database simply does not know.
        """
        if not ip or not self._enabled or not self.available:
            return None
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return None
        if address.is_private or address.is_loopback or address.is_link_local:
            return None
        try:
            record = self._open().get(ip)
        except (OSError, ValueError):
            logger.warning("GeoIP lookup failed for %s", ip, exc_info=True)
            return None
        if not isinstance(record, dict):
            return None
        code = record.get("country", {}).get("iso_code")
        return code if isinstance(code, str) else None

    def reload(self) -> bool:
        """Drop the cached reader; the next lookup reopens the file.

        Returns whether a database is present after the reload.
        """
        reader, self._reader = self._reader, None
        if reader is not None:
            reader.close()
        return self.available

    def _open(self) -> Any:
        if self._reader is None:
            self._reader = maxminddb.open_database(self._db_path)
        return self._reader

    async def download(self) -> Path:
        """Fetch the current GeoLite2 database and swap it in atomically.

        Only the download itself talks to the network — MaxMind's free
        GeoLite2 feed, authenticated by the license key. The archive's
        single ``.mmdb`` member is extracted to a temporary file beside
        the destination and moved into place, so a crash mid-download
        never leaves a half-written database for lookups to read.
        """
        if not self._license_key:
            raise RuntimeError("GeoIP downloads need MG_GEOIP_LICENSE_KEY")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            prefix="geolite-", suffix=".tar.gz", delete=False
        )
        try:
            client = self._client or httpx.AsyncClient(
                follow_redirects=True, timeout=httpx.Timeout(120.0)
            )
            owns_client = self._client is None
            try:
                response = await client.get(
                    GEOLITE_URL,
                    params={"edition_id": GEOLITE_EDITION, "license_key": self._license_key},
                )
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    handle.write(chunk)
            finally:
                if owns_client:
                    await client.aclose()
            handle.close()

            staged = self._db_path.with_suffix(".mmdb.tmp")
            with tarfile.open(handle.name, "r:gz") as archive:
                # The archive holds one directory with the .mmdb inside;
                # the member's own path is never used as a destination.
                members = [m for m in archive.getmembers() if m.name.endswith(".mmdb")]
                if not members:
                    raise RuntimeError("GeoLite2 archive contains no database")
                extracted = archive.extractfile(members[0])
                if extracted is None:  # pragma: no cover — tarfile guarantees it
                    raise RuntimeError("GeoLite2 archive has no readable database")
                with staged.open("wb") as destination:
                    while chunk := extracted.read(1024 * 1024):
                        destination.write(chunk)
            os.replace(staged, self._db_path)
        finally:
            handle.close()
            os.unlink(handle.name)
        self.reload()
        logger.info("GeoIP database refreshed at %s", self._db_path)
        return self._db_path
