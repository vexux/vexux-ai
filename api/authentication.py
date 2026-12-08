"""Synthetic, process-local authentication for explicitly enabled demos."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from starlette.authentication import AuthCredentials, SimpleUser, UnauthenticatedUser

from core.audit_logger import emit as emit_audit
from core.contracts.audit import make_event
from core.config import AuthConfig, load_auth_config_from_env


SESSION_COOKIE = "vexux_demo_session"
CSRF_COOKIE = "vexux_demo_csrf"
CSRF_HEADER = "x-csrf-token"
DEMO_ORIGIN_REGEX = r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?$"
_PBKDF2_ITERATIONS = 240_000
_PASSWORD_MIN_LENGTH = 8


class DemoAuthConfigurationError(ValueError):
    """Raised when demo authentication is unsafe or incomplete."""


@dataclass(frozen=True)
class DemoAccount:
    username: str
    display_name: str
    account_role: str
    scopes: tuple[str, ...]
    salt: bytes
    password_hash: bytes


@dataclass(frozen=True)
class DemoSession:
    username: str
    display_name: str
    account_role: str
    scopes: tuple[str, ...]
    csrf_token: str
    expires_at: float


_sessions: dict[str, DemoSession] = {}
_session_lock = threading.RLock()
_account_cache_lock = threading.Lock()
_account_cache_secret = secrets.token_bytes(32)
_account_cache_fingerprint: bytes | None = None
_account_cache: tuple[DemoAccount, ...] = ()


def is_allowed_demo_origin(origin: str | None) -> bool:
    """Allow only HTTP(S) origins on the explicit local loopback hostnames."""
    if not origin or not re.fullmatch(DEMO_ORIGIN_REGEX, origin, re.IGNORECASE):
        return False
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.lower() in {"http", "https"}
        and parsed.hostname is not None
        and parsed.hostname.lower() in {"localhost", "127.0.0.1"}
    )


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )


def validate_demo_auth_config(config: AuthConfig) -> None:
    if config.mode != "demo":
        return
    if config.environment in {"prod", "production"}:
        raise DemoAuthConfigurationError(
            "VEXUX_AUTH_MODE=demo is forbidden when APP_ENV or ENVIRONMENT "
            "is production."
        )
    if config.environment not in {"development", "local", "demo", "test"}:
        raise DemoAuthConfigurationError(
            "Demo authentication is allowed only in local, development, demo, "
            "or test environments."
        )

    identities = (
        (config.admin_username, config.admin_password, "admin"),
        (config.support_username, config.support_password, "support"),
    )
    normalized_usernames = [username.strip().casefold() for username, _, _ in identities]
    if any(not username or len(username) > 128 for username in normalized_usernames):
        raise DemoAuthConfigurationError(
            "Demo usernames must contain between 1 and 128 characters."
        )
    if len(set(normalized_usernames)) != len(normalized_usernames):
        raise DemoAuthConfigurationError("Demo usernames must be unique.")
    for _, password, account_name in identities:
        if (
            not password
            or not password.strip()
            or len(password) < _PASSWORD_MIN_LENGTH
            or len(password) > 256
        ):
            raise DemoAuthConfigurationError(
                f"VEXUX_DEMO_{account_name.upper()}_PASSWORD must be configured "
                f"with {_PASSWORD_MIN_LENGTH} to 256 characters and must not be blank."
            )


def _configured_accounts(config: AuthConfig) -> tuple[DemoAccount, ...]:
    global _account_cache, _account_cache_fingerprint
    validate_demo_auth_config(config)
    if config.mode != "demo":
        raise DemoAuthConfigurationError(
            "Demo authentication is disabled. Set VEXUX_AUTH_MODE=demo for a "
            "local demonstration."
        )

    credential_values = (
        config.admin_username,
        config.admin_password or "",
        config.support_username,
        config.support_password or "",
    )
    fingerprint = hmac.new(
        _account_cache_secret,
        "\0".join(credential_values).encode("utf-8"),
        hashlib.sha256,
    ).digest()
    with _account_cache_lock:
        if fingerprint == _account_cache_fingerprint:
            return _account_cache

        definitions = (
            (
                config.admin_username,
                config.admin_password,
                "Synthetic Admin",
                "admin",
                (
                    "fraud:investigator",
                    "fraud:customer:*",
                    "fraud:dashboard:read",
                    "fraud:audit:read",
                    "fraud:status:read",
                    "fraud:conversation:read",
                    "fraud:conversation:write",
                ),
            ),
            (
                config.support_username,
                config.support_password,
                "Synthetic Support",
                "support",
                (
                    "fraud:support",
                    "fraud:status:read",
                    "support:conversation:read",
                    "support:conversation:write",
                ),
            ),
        )
        _account_cache = tuple(
            DemoAccount(
                username=username.strip(),
                display_name=display_name,
                account_role=account_role,
                scopes=scopes,
                salt=salt,
                password_hash=_password_hash(password, salt),
            )
            for username, password, display_name, account_role, scopes in definitions
            if password is not None
            for salt in (secrets.token_bytes(16),)
        )
        _account_cache_fingerprint = fingerprint
        return _account_cache

def initialize_demo_accounts(config: AuthConfig) -> None:
    """Derive and retain salted password hashes at startup."""
    if config.mode == "demo":
        _configured_accounts(config)


def issue_demo_session(
    username: str,
    password: str,
    config: AuthConfig | None = None,
) -> tuple[str, DemoSession] | None:
    settings = config or load_auth_config_from_env()
    accounts = _configured_accounts(settings)
    candidate_name = username.strip().casefold()
    if not password or not password.strip() or len(password) > 256:
        return None
    selected = next(
        (account for account in accounts if account.username.casefold() == candidate_name),
        None,
    )
    if selected is None:
        salt = b"vexux-demo-dummy!"
        hmac.compare_digest(_password_hash(password, salt), _password_hash("invalid", salt))
        return None

    supplied_hash = _password_hash(password, selected.salt)
    if not hmac.compare_digest(supplied_hash, selected.password_hash):
        return None

    token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    session = DemoSession(
        username=selected.username,
        display_name=selected.display_name,
        account_role=selected.account_role,
        scopes=selected.scopes,
        csrf_token=csrf_token,
        expires_at=time.time() + settings.session_ttl_seconds,
    )
    with _session_lock:
        _sessions[_token_key(token)] = session
    return token, session


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_demo_session(token: str | None) -> tuple[DemoSession | None, bool]:
    """Return a live session and whether the supplied token needs clearing."""
    if not token:
        return None, False
    key = _token_key(token)
    with _session_lock:
        session = _sessions.get(key)
        if session is None:
            return None, True
        if session.expires_at <= time.time():
            del _sessions[key]
            return None, True
        return session, False


def revoke_demo_session(token: str | None) -> None:
    if token:
        with _session_lock:
            _sessions.pop(_token_key(token), None)


def clear_demo_sessions() -> None:
    """Clear process-local demo sessions; intended for tests and shutdown."""
    with _session_lock:
        _sessions.clear()


def session_public_payload(session: DemoSession) -> dict[str, Any]:
    security_role = (
        "support"
        if "fraud:support" in session.scopes
        else "investigator"
        if "fraud:investigator" in session.scopes
        else "support"
    )
    return {
        "username": session.username,
        "display_name": session.display_name,
        "role": session.account_role,
        "security_role": security_role,
        "scopes": list(session.scopes),
        "synthetic_identity": True,
        "expires_at": int(session.expires_at),
    }


class DemoAuthenticationMiddleware:
    """Populate trusted ASGI identity from the opaque demo session cookie."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        try:
            config = load_auth_config_from_env()
            validate_demo_auth_config(config)
        except (DemoAuthConfigurationError, ValueError) as exc:
            await _send_json(send, 503, {"detail": str(exc)})
            return

        if config.mode != "demo":
            await self.app(scope, receive, send)
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        cookies = _parse_cookies(headers.get("cookie", ""))
        raw_token = cookies.get(SESSION_COOKIE)
        session, clear_cookie = get_demo_session(raw_token)

        scope["user"] = (
            SimpleUser(session.username) if session else UnauthenticatedUser()
        )
        scope["auth"] = AuthCredentials(session.scopes if session else ())
        scope["vexux.demo_session"] = session

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        origin = headers.get("origin")
        if method in {"POST", "PUT", "PATCH", "DELETE"}:
            if (session is not None or path == "/api/v1/auth/login") and (
                not is_allowed_demo_origin(origin)
            ):
                if session is not None:
                    _audit_demo_authorization_denial(
                        scope,
                        session,
                        "origin_validation_failed",
                    )
                await _send_json(send, 403, {"detail": "Request origin is not authorized."})
                return
            if path != "/api/v1/auth/login" and session is not None:
                header_token = headers.get(CSRF_HEADER, "")
                cookie_token = cookies.get(CSRF_COOKIE, "")
                if not (
                    header_token
                    and cookie_token
                    and hmac.compare_digest(header_token, session.csrf_token)
                    and hmac.compare_digest(cookie_token, session.csrf_token)
                ):
                    _audit_demo_authorization_denial(
                        scope,
                        session,
                        "csrf_validation_failed",
                    )
                    await _send_json(send, 403, {"detail": "CSRF validation failed."})
                    return

        async def send_with_expiration(message):
            if message["type"] == "http.response.start" and clear_cookie:
                headers_out = list(message.get("headers", []))
                headers_out.extend(_expired_cookie_headers(config.cookie_secure))
                message["headers"] = headers_out
            await send(message)

        await self.app(scope, receive, send_with_expiration)


def _audit_demo_authorization_denial(
    scope: dict,
    session: DemoSession,
    reason: str,
) -> None:
    """Audit authenticated demo-session request denials without request data."""
    actor_id = (
        "support_user"
        if "fraud:support" in session.scopes
        else "investigator"
        if "fraud:investigator" in session.scopes
        else None
    )
    if actor_id is None:
        return

    path = scope.get("path", "")
    if path.startswith("/api/v1/conversations/"):
        path = "/api/v1/conversations/{conversation_id}"
    elif path.startswith("/api/v1/orchestrator/"):
        path = "/api/v1/orchestrator/{request_id}/trace"
    emit_audit(make_event(
        "authorization_denied",
        request_id=secrets.token_urlsafe(16),
        status="denied",
        resource_type="api_route",
        resource_name=path,
        action=str(scope.get("method", "unknown")).lower(),
        metadata={
            "actor_id": actor_id,
            "http_status": 403,
            "reason": reason,
        },
    ))


def _parse_cookies(cookie_header: str) -> dict[str, str]:
    cookies = {}
    for item in cookie_header.split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name:
            cookies[name] = value
    return cookies


def _expired_cookie_headers(secure: bool) -> list[tuple[bytes, bytes]]:
    secure_part = "; Secure" if secure else ""
    return [
        (
            b"set-cookie",
            f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax{secure_part}".encode(),
        ),
        (
            b"set-cookie",
            f"{CSRF_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax{secure_part}".encode(),
        ),
    ]


async def _send_json(send, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({"type": "http.response.body", "body": body})


def set_session_cookies(response, token: str, session: DemoSession, config: AuthConfig) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=config.session_ttl_seconds,
        httponly=True,
        secure=config.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        session.csrf_token,
        max_age=config.session_ttl_seconds,
        httponly=False,
        secure=config.cookie_secure,
        samesite="lax",
        path="/",
    )


def delete_session_cookies(response, config: AuthConfig) -> None:
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        secure=config.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.delete_cookie(
        CSRF_COOKIE,
        httponly=False,
        secure=config.cookie_secure,
        samesite="lax",
        path="/",
    )


def require_demo_mode(config: AuthConfig | None = None) -> AuthConfig:
    settings = config or load_auth_config_from_env()
    validate_demo_auth_config(settings)
    if settings.mode != "demo":
        raise DemoAuthConfigurationError(
            "Synthetic demo authentication is disabled. Set "
            "VEXUX_AUTH_MODE=demo in a local environment to enable it."
        )
    return settings
