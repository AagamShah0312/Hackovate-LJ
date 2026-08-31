"""Authentication for the admin API.

There are two ways in, and both end up as a bearer token:

**Password (humans).** The admin console asks for a password. It is posted to
``POST /api/admin/login``, checked *server side* against a salted PBKDF2 hash,
and exchanged for a short-lived signed session token.

    Why not just compare the password in JavaScript? Because the dashboard is a
    static file anyone can read. A client-side check is a UI affordance, not
    security -- "view source" defeats it. The password must never reach the
    browser's decision-making.

**``ADMIN_TOKEN`` (scripts).** A static bearer token from the environment, for
``curl`` and CI. Optional.

Session tokens are HMAC-signed and carry their own expiry, so nothing has to be
stored server side and every uvicorn worker can verify one independently.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secrets import compare_digest, token_bytes, token_hex  # noqa: E402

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

# The seed password for the admin console. Override with the ADMIN_PASSWORD
# environment variable; set it to an empty string to disable password login.
DEFAULT_ADMIN_PASSWORD = "Admin123"

# Session tokens live this long. Short enough to limit damage, long enough not
# to interrupt someone doing a batch of edits.
SESSION_TTL_SECONDS = 12 * 3600

# PBKDF2 work factor. OWASP suggests 600k for SHA-256; 200k keeps the login
# round trip under ~150 ms on a small Render instance while still being far
# outside the range of a cheap GPU attack.
PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16

MIN_PASSWORD_LENGTH = 8


def configured_token() -> str | None:
    """The configured static admin token, or ``None``."""
    token = (os.getenv("ADMIN_TOKEN") or "").strip()
    return token or None


def configured_password() -> str | None:
    """The seed password, or ``None`` if password login is disabled.

    An explicitly empty ``ADMIN_PASSWORD`` disables password login (leaving
    ``ADMIN_TOKEN`` as the only way in).
    """
    raw = os.getenv("ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
    return raw if raw != "" else None


def using_default_password() -> bool:
    """True while the console password is still the shipped default."""
    state = _admin_state()
    return bool(state.get("using_default_password", True))


def admin_enabled() -> bool:
    """Admin is reachable if either mechanism is configured."""
    return configured_token() is not None or configured_password() is not None


# --------------------------------------------------------------------------
# Password hashing and admin credential state
# --------------------------------------------------------------------------
_ADMIN_LOCK = threading.Lock()


def _hash_password(password: str, salt: bytes) -> str:
    """PBKDF2-HMAC-SHA256. Slow on purpose: password hashes get stolen."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    ).hex()


def _seed_admin_state() -> dict:
    """Build the initial credential state from the configured password."""
    password = configured_password()
    if password is None:
        return {}
    return _build_admin_state(password, is_default=(password == DEFAULT_ADMIN_PASSWORD))


def _build_admin_state(password: str, is_default: bool) -> dict:
    salt = token_bytes(SALT_BYTES)
    return {
        "password_salt": salt.hex(),
        "password_hash": _hash_password(password, salt),
        "signing_secret": token_hex(32),
        "using_default_password": is_default,
        "password_changed_at": time.time(),
    }


def _admin_state(create: bool = True) -> dict:
    """Load the credential state, seeding it on first use.

    Seeding writes, so it is guarded by a lock: two workers racing to create
    the file would otherwise both compute a signing secret, and tokens minted
    by one would be rejected by the other.
    """
    from src import store  # imported lazily: store must not import security

    with _ADMIN_LOCK:
        state = store.load_admin()
        if not state and create:
            state = _seed_admin_state()
            if state:
                store.save_admin(state)
        return state


def verify_password(password: str) -> bool:
    """Constant-time check of ``password`` against the stored hash."""
    state = _admin_state()
    salt_hex, expected = state.get("password_salt"), state.get("password_hash")
    if not salt_hex or not expected:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    # Always hash, even on a wrong password, so the response time does not
    # reveal whether the account exists.
    candidate = _hash_password(password, salt)
    return compare_digest(candidate, expected)


def change_password(current_password: str, new_password: str) -> dict:
    """Replace the console password. Returns a summary for the caller."""
    if not verify_password(current_password):
        raise ValueError("Current password is incorrect.")

    new_password = (new_password or "").strip()
    if len(new_password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"New password must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    if new_password.lower() in OBVIOUS_TOKENS:
        raise ValueError("That password is too easy to guess. Choose another.")

    state = _admin_state()
    updated = _build_admin_state(
        new_password, is_default=(new_password == DEFAULT_ADMIN_PASSWORD)
    )
    # Keep the signing secret across password changes so existing sessions
    # stay valid -- otherwise changing your password would not log out an
    # attacker who already has a session token. Rotating the secret is what
    # would invalidate them.
    updated["signing_secret"] = state.get("signing_secret") or updated["signing_secret"]

    from src import store

    with _ADMIN_LOCK:
        store.save_admin(updated)
    return {
        "changed": True,
        "using_default_password": updated["using_default_password"],
        "note": "Existing sessions stay valid until they expire.",
    }


# --------------------------------------------------------------------------
# Session tokens
# --------------------------------------------------------------------------
def _signing_secret() -> bytes:
    state = _admin_state()
    secret = state.get("signing_secret")
    if not secret:
        return b""
    return bytes.fromhex(secret) if isinstance(secret, str) else secret


def issue_session_token(ttl_seconds: int = SESSION_TTL_SECONDS) -> dict:
    """Mint an HMAC-signed, self-expiring bearer token."""
    expires_at = int(time.time()) + int(ttl_seconds)
    signature = hmac.new(
        _signing_secret(), str(expires_at).encode("ascii"), hashlib.sha256
    ).hexdigest()
    return {
        "token": f"{expires_at}.{signature}",
        "expires_at": expires_at,
        "expires_in_seconds": int(ttl_seconds),
    }


def verify_session_token(token: str) -> bool:
    """Check signature and expiry. Stateless: any worker can validate."""
    if not token or "." not in token:
        return False
    payload, _, signature = token.rpartition(".")
    try:
        expires_at = int(payload)
    except ValueError:
        return False

    expected = hmac.new(
        _signing_secret(), str(expires_at).encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not compare_digest(signature, expected):
        return False
    return time.time() < expires_at


def token_is_obvious(token: str) -> bool:
    return token.strip().lower() in OBVIOUS_TOKENS


def token_quality_warnings() -> list[str]:
    """Startup warnings about a weak admin configuration."""
    warnings = []

    if not admin_enabled():
        return []  # disabled is a perfectly safe configuration

    if using_default_password():
        warnings.append(
            f"The admin console password is still the default ({DEFAULT_ADMIN_PASSWORD}). "
            "Change it in Admin → Security, or set the ADMIN_PASSWORD environment variable."
        )

    token = configured_token()
    if token is None:
        # No static token: password login only, which is a safe configuration.
        if os.getenv("ALLOWED_ORIGINS", "*").strip() in ("", "*"):
            warnings.append(
                "ALLOWED_ORIGINS is '*' while the admin API is enabled. Restrict it to "
                "the origins that actually need to call this service."
            )
        return warnings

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
    if not admin_enabled():
        raise HTTPException(
            status_code=503,
            detail=(
                "Admin API is disabled. Set ADMIN_PASSWORD (for the console) or "
                "ADMIN_TOKEN (for scripts) to enable it."
            ),
        )

    key = _client_key(request)
    if _is_locked_out(key):
        raise HTTPException(
            status_code=429,
            detail="Too many failed admin attempts. Try again in a few minutes.",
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

    # Two accepted forms: the static ADMIN_TOKEN, or a signed session token
    # issued by /api/admin/login.
    expected = configured_token()
    if expected is not None and compare_digest(supplied, expected):
        _note_success(key)
        return

    if verify_session_token(supplied):
        _note_success(key)
        return

    reject("Invalid admin token.")
