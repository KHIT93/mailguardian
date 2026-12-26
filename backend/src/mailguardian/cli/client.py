"""HTTP client, saved profile and error handling for the ``mgctl`` companion.

Daily operations talk to the running API as a signed-in user (bearer
token), reusing its validation, domain scoping and audit trail. The
profile lives in ``~/.config/mailguardian/cli.toml`` (mode 0600) and
holds the server URL plus a long-lived API token; ``MG_CLI_URL`` and
``MG_CLI_TOKEN`` override the file for CI and automation.
"""

import functools
import json
import os
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import typer

from mailguardian.cli import output
from mailguardian.config import get_settings

API_PREFIX = "/api/v1"
DEFAULT_URL = "http://localhost:8000"


class ApiError(Exception):
    """A request failed or returned an API error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def config_path() -> Path:
    """Where the saved CLI profile lives."""
    override = get_settings().cli_config_file
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "mailguardian" / "cli.toml"


def load_profile() -> dict[str, str]:
    """Read the saved profile; an absent or broken file is simply empty."""
    path = config_path()
    if not path.exists():
        return {}
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return {
        key: value
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str)
    }


def save_profile(
    *,
    url: str,
    token: str,
    token_uuid: str | None = None,
    email: str | None = None,
) -> Path:
    """Write the profile with owner-only permissions."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"url = {json.dumps(url)}",
        f"token = {json.dumps(token)}",
    ]
    if token_uuid:
        lines.append(f"token_uuid = {json.dumps(token_uuid)}")
    if email:
        lines.append(f"email = {json.dumps(email)}")
    # Create with owner-only permissions from the very first byte; an
    # existing file keeps its mode across truncation, so chmod as well.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    path.chmod(0o600)
    return path


def clear_profile() -> bool:
    """Remove the saved profile; report whether a file was removed."""
    path = config_path()
    if not path.exists():
        return False
    path.unlink()
    return True


def _connection(require_token: bool) -> tuple[str, str | None]:
    settings = get_settings()
    profile = load_profile()
    url = (settings.cli_url or profile.get("url") or "").rstrip("/")
    token = settings.cli_token or profile.get("token")
    if not url:
        raise ApiError(
            "No server URL configured: set MG_CLI_URL or run `mgctl login --url URL`"
        )
    if require_token and not token:
        raise ApiError(
            "Not signed in: run `mgctl login` or set MG_CLI_TOKEN for automation"
        )
    return url, token


def _new_http_client(url: str) -> httpx.Client:
    return httpx.Client(
        base_url=url,
        headers={"User-Agent": "mgctl"},
        timeout=30.0,
        follow_redirects=True,
    )


def _error_from_response(response: httpx.Response, data: Any) -> ApiError:
    detail = data.get("detail") if isinstance(data, dict) else data
    code: str | None = None
    if isinstance(detail, dict):
        code = detail.get("code")
        message = detail.get("message") or json.dumps(detail)
    elif isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                location = ".".join(
                    str(part) for part in item.get("loc", []) if part != "body"
                )
                text = item.get("msg", "invalid")
                parts.append(f"{location}: {text}" if location else text)
            else:
                parts.append(str(item))
        message = "; ".join(parts)
    elif isinstance(detail, str):
        message = detail
    else:
        message = f"HTTP {response.status_code}"
    return ApiError(message, status_code=response.status_code, code=code)


class ApiClient:
    """Small synchronous wrapper around the MailGuardian HTTP API."""

    def __init__(
        self,
        url: str,
        token: str | None = None,
        *,
        http: httpx.Client | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self._owns_http = http is None
        self._http = http if http is not None else _new_http_client(self.url)

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "ApiClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        clean_params = {
            key: value for key, value in (params or {}).items() if value is not None
        }
        try:
            response = self._http.request(
                method,
                f"{API_PREFIX}{path}",
                params=clean_params or None,
                json=json_body,
                headers=self._headers(),
            )
        except httpx.RequestError as exc:
            raise ApiError(f"Could not reach {self.url}: {exc}") from exc
        if response.status_code == 204 or not response.content:
            data: Any = None
        else:
            try:
                data = response.json()
            except ValueError:
                data = response.text
        if response.status_code >= 400:
            raise _error_from_response(response, data)
        return data

    def get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params)

    def post(
        self,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return self.request("POST", path, json_body=json_body, params=params)

    def patch(self, path: str, *, json_body: Any = None) -> Any:
        return self.request("PATCH", path, json_body=json_body)

    def put(self, path: str, *, json_body: Any = None) -> Any:
        return self.request("PUT", path, json_body=json_body)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def download(self, path: str) -> bytes:
        try:
            response = self._http.get(
                f"{API_PREFIX}{path}", headers=self._headers()
            )
        except httpx.RequestError as exc:
            raise ApiError(f"Could not reach {self.url}: {exc}") from exc
        if response.status_code >= 400:
            data: Any
            try:
                data = response.json()
            except ValueError:
                data = response.text
            raise _error_from_response(response, data)
        return response.content


def open_client(*, require_token: bool = True) -> ApiClient:
    """A client for the saved profile (or environment overrides)."""
    url, token = _connection(require_token)
    return ApiClient(url, token)


def handle_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn API failures into a clean message and exit status 1."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ApiError as exc:
            if output.is_json():
                typer.echo(json.dumps({"error": str(exc)}), err=True)
            else:
                typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc

    return wrapper
