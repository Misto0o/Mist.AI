"""Optional website accounts: who is signed in on which browser.

Chat never calls this file, so guests aren't affected if it or Supabase fails.
The cookie holds a random token; Supabase stores only its SHA-256.
"""

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from itsdangerous import BadData, URLSafeTimedSerializer
from supabase import ClientOptions, create_client

from api_key_system import SUPABASE_KEY, SUPABASE_URL

# __Host-: browsers accept it only over HTTPS, for this exact site and no subdomain.
COOKIE = "__Host-mist_account"
SIGN_IN_SECS = 30 * 24 * 60 * 60
PASS_SECS = 15 * 60

# Its own client: the shared one waits up to 120 seconds, and a few stuck account
# requests would then hold the threads that chat needs.
_db = create_client(
    SUPABASE_URL, SUPABASE_KEY, options=ClientOptions(postgrest_client_timeout=4)
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(google_id: str, email: str, old_token: str = "") -> str:
    """Saves the user and a new sign-in. Returns the cookie value."""
    user = (
        _db.table("users")
        .upsert({"google_id": google_id, "email": email}, on_conflict="google_id")
        .execute()
        .data[0]
    )
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    sessions = _db.table("account_sessions")
    sessions.insert(
        {
            "token_hash": _hash(token),
            "user_id": user["id"],
            "expires_at": (now + timedelta(seconds=SIGN_IN_SECS)).isoformat(),
        }
    ).execute()
    _db.table("account_sessions").delete().lt("expires_at", now.isoformat()).execute()
    if old_token:
        sign_out(old_token)
    return token


def signed_in_user(token: str):
    """{"id", "email", "google_id"} of the user this cookie belongs to, or None.

    Raises if Supabase can't be reached, so that never looks like "signed out"."""
    if not token:
        return None
    rows = (
        _db.table("account_sessions")
        .select("user_id")
        .eq("token_hash", _hash(token))
        .gt("expires_at", datetime.now(timezone.utc).isoformat())
        .execute()
        .data
    )
    if not rows:
        return None
    users = (
        _db.table("users")
        .select("id, email, google_id")
        .eq("id", rows[0]["user_id"])
        .execute()
        .data
    )
    return users[0] if users else None


# Chat goes to another address than the cookie's, so a signed-in browser shows chat
# this pass instead. It is signed, not encrypted: it only ever goes to its owner.
def _pass_signer():
    return URLSafeTimedSerializer(
        os.environ["FLASK_SECRET_KEY"],
        salt="mist-chat-pass",
        signer_kwargs={"key_derivation": "hmac", "digest_method": hashlib.sha256},
    )


def make_pass(user) -> str:
    return _pass_signer().dumps({"google_id": user["google_id"], "email": user["email"]})


def read_pass(value):
    """{"google_id", "email"} from a pass this server signed in the last 15 minutes,
    or None, which means guest."""
    if not isinstance(value, str) or not 0 < len(value) <= 2000:
        return None
    try:
        return _pass_signer().loads(value, max_age=PASS_SECS)
    except BadData:
        return None


def sign_out(token: str) -> None:
    _db.table("account_sessions").delete().eq("token_hash", _hash(token)).execute()
