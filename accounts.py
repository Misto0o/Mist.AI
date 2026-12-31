"""Optional website accounts: who is signed in on which browser.

Chat never calls this file, so guests aren't affected if it or Supabase fails.
The cookie holds a random token; Supabase stores only its SHA-256.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from supabase import ClientOptions, create_client

from api_key_system import SUPABASE_KEY, SUPABASE_URL

# __Host-: browsers accept it only over HTTPS, for this exact site and no subdomain.
COOKIE = "__Host-mist_account"
SIGN_IN_SECS = 30 * 24 * 60 * 60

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
    """{"id", "email"} of the user this cookie belongs to, or None.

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
        _db.table("users").select("id, email").eq("id", rows[0]["user_id"]).execute().data
    )
    return users[0] if users else None


def sign_out(token: str) -> None:
    _db.table("account_sessions").delete().eq("token_hash", _hash(token)).execute()
