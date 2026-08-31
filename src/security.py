"""Authentication for the admin API.

Design decisions, in order of importance:

1. **Off by default.** If ``ADMIN_TOKEN`` is not set, every admin endpoint
   returns 503. You cannot accidentally ship an open write API by forgetting to
   configure something.
2. **Bearer token, compared in constant time.** ``secrets.compare_digest``
   avoids leaking the token through timing differences.
3. **No token in the repo, ever.** Generate one with
   ``python -c "import secrets; print(secrets.token_urlsafe(32))"`` and put it
   in the environment (Render dashboard, or ``.env`` locally).
4. **The dashboard never embeds it.** The admin UI asks for the token at
   runtime and keeps it in ``sessionStorage``, so it is not baked into a
   static file that anyone can read.

Known limitation: a wildcard CORS policy plus a browser-held token means a
malicious site could replay the token if it could read it. It cannot read
``sessionStorage`` cross-origin, so this is acceptable for a demo — but set a
real ``ALLOWED_ORIGINS`` list before putting this anywhere sensitive.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secrets import compare_digest  # noqa: E402

from fastapi import Header, HTTPException, Request  # noqa: E402

# Tokens we refuse to accept even if configured: they are the sort of thing
# people paste in and then forget to change.
OBVIOUS_TOKENS = {
    "changeme", "change-me", "change-me-in-production", "admin", "password",
    "token", "secret", "test", "1234", "12345", "123456", "letmein",
    "local-dev-token", "dev", "development",
}

# A token shorter than this is brute-forceable.
MIN_TOKEN_LENGTH = 12


def configured_token() -> str | None:
    """The configured admin token, or ``None`` if admin is disabled."""
    token = (os.getenv("ADMIN_TOKEN") or "").strip()
    return token or None


def admin_enabled() -> bool:
    return configured_token() is not None


def token_is_obvious(token: str) -> bool:
    return token.strip().lower() in OBVIOUS_TOKENS


def token_quality_warnings() -> list[str]:
    """Startup warnings about a weak admin configuration."""
    token = configured_token()
    if token is None:
        return []  # disabled is a perfectly safe configuration

    warnings = []
    if token_is_obvious(token):
        warnings.append(
            "ADMIN_TOKEN is a well-known placeholder. Generate a real one with: "
            "python -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )
    if len(token) < MIN_TOKEN_LENGTH:
        warnings.append(
            f"ADMIN_TOKEN is only {len(token)} characters; use at least {MIN_TOKEN_LENGTH}."
        )
    if os.getenv("ALLOWED_ORIGINS", "*").strip() in ("", "*"):
        warnings.append(
            "ALLOWED_ORIGINS is '*' while the admin API is enabled. Restrict it to the "
            "origins that actually need to call this service."
        )
    return warnings


# --------------------------------------------------------------------------
# Brute-force protection
# --------------------------------------------------------------------------
# A 32-character random token is not guessable, but operators pick weak ones.
# This caps how fast a single client can try. In-process only: behind a load
# balancer each worker counts separately, which is fine for a demo.
_FAILED_ATTEMPTS: dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()
WINDOW_SECONDS = 300.0
MAX_FAILURES = 10


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_locked_out(key: str) -> bool:
    now = time.monotonic()
    with _RATE_LOCK:
        attempts = [t for t in _FAILED_ATTEMPTS.get(key, []) if now - t < WINDOW_SECONDS]
        if attempts:
            _FAILED_ATTEMPTS[key] = attempts
        else:
            _FAILED_ATTEMPTS.pop(key, None)
        return len(attempts) >= MAX_FAILURES


def _note_failure(key: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        attempts = [t for t in _FAILED_ATTEMPTS.get(key, []) if now - t < WINDOW_SECONDS]
        attempts.append(now)
        _FAILED_ATTEMPTS[key] = attempts


def _note_success(key: str) -> None:
    with _RATE_LOCK:
        _FAILED_ATTEMPTS.pop(key, None)


def require_admin(
    request: Request,
    authorization: str | None = Header(
        default=None,
        description="Bearer <ADMIN_TOKEN>",
        alias="Authorization",
    ),
) -> None:
    """FastAPI dependency: reject anything without a valid admin token."""
    expected = configured_token()
    if expected is None:
        raise HTTPException(
            status_code=503,
            detail="Admin API is disabled. Set the ADMIN_TOKEN environment variable to enable it.",
        )

    key = _client_key(request)
    if _is_locked_out(key):
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed admin attempts. Try again in a few minutes.",
            headers={"Retry-After": "300"},
        )

    def reject(detail: str) -> None:
        _note_failure(key)
        raise HTTPException(
            status_code=401,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not authorization or not authorization.lower().startswith("bearer "):
        # Same message for missing and wrong tokens: do not confirm anything.
        reject("Invalid admin token. Expected: Authorization: Bearer <token>")

    supplied = authorization[7:].strip()
    if not compare_digest(supplied, expected):
        reject("Invalid admin token.")

    _note_success(key)
