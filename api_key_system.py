# API Key & Rate Limiting System for Mist.AI (Supabase)

import os
import secrets
import time
from datetime import datetime
from functools import wraps
from flask import request, jsonify
from postgrest.exceptions import APIError
from supabase import create_client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase_client = create_client(SUPABASE_URL, SUPABASE_KEY)


# Generates a unique API key with mistai_ prefix
def generate_api_key():
    return f"mistai_{secrets.token_hex(24)}"


def hash_api_key(api_key):
    import hashlib

    return hashlib.sha256(api_key.encode()).hexdigest()


def _find_key(column, value):
    rows = (
        supabase_client.table("api_keys")
        .select("*")
        .eq(column, value)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


# Fetches API key info by the key's hash. Falls back to the readable key, so keys
# without a hash yet (and a database without the new columns) keep working.
def get_api_key_info(api_key: str):
    try:
        row = _find_key("key_hash", hash_api_key(api_key))
        if row:
            return row
    except Exception as e:
        print("Key hash lookup failed, trying the old way:", type(e).__name__)

    try:
        row = _find_key("api_key", api_key)
        if row:
            # Must stop appearing before the readable keys can ever be erased.
            print(f"API key {row['id']} was matched the old way (no hash)")
        return row
    except Exception:
        return None


# Rate limiting per API key (30 requests per minute by default)
def check_rate_limit(api_key: str, limit_per_minute: int = 30):
    bucket = int(time.time() // 60)

    try:
        res = (
            supabase_client.table("rate_limits")
            .select("*")
            .eq("api_key", api_key)
            .eq("minute_bucket", bucket)
            .execute()
        )

        data = res.data
        current = data[0]["request_count"] if data else 0

        if current >= limit_per_minute:
            return False, current, limit_per_minute

        if data:
            supabase_client.table("rate_limits").update(
                {"request_count": current + 1}
            ).eq("api_key", api_key).eq("minute_bucket", bucket).execute()
        else:
            supabase_client.table("rate_limits").insert(
                {"api_key": api_key, "minute_bucket": bucket, "request_count": 1}
            ).execute()

        return True, current + 1, limit_per_minute

    except Exception as e:
        print("Rate limit error:", e)
        return True, 0, limit_per_minute  # fail open


# Logs API usage statistics and increments request count
def log_api_usage(api_key, model, message_len, response_len, status):
    try:
        # Insert usage log
        supabase_client.table("api_usage").insert(
            {
                "api_key": api_key,
                "model": model,
                "message_length": message_len,
                "response_length": response_len,
                "status_code": status,
            }
        ).execute()

        # Increment total request count for this key
        key_data = get_api_key_info(api_key)
        if key_data:
            supabase_client.table("api_keys").update(
                {
                    "requests_total": (key_data.get("requests_total", 0) + 1),
                    "last_used": datetime.utcnow().isoformat(),
                }
            ).eq("api_key", api_key).execute()

    except Exception as e:
        print("Usage log error:", e)


# Deactivates the API key with this row id. Returns False when no key has it.
# Raises if Supabase can't be reached, so a failure never looks like a success.
def revoke_api_key(key_id: str):
    res = (
        supabase_client.table("api_keys")
        .update({"is_active": False})
        .eq("id", key_id)
        .execute()
    )
    return bool(res.data)


# Flask decorator to validate API key and enforce rate limits on protected routes
def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):

        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return (
                jsonify(
                    {
                        "error": "Missing Authorization header",
                        "example": "Authorization: Bearer mistai_xxxxx",
                    }
                ),
                401,
            )

        api_key = auth.replace("Bearer ", "").strip()

        key = get_api_key_info(api_key)

        if not key or not key.get("is_active"):
            return jsonify({"error": "Invalid or revoked API key"}), 403

        allowed, current, limit = check_rate_limit(api_key)

        if not allowed:
            return (
                jsonify(
                    {"error": "Rate limit exceeded", "current": current, "limit": limit}
                ),
                429,
            )

        request.api_key = api_key
        request.api_key_info = key

        return f(*args, **kwargs)

    return decorated


# Creates a new API key for a user
def create_api_key(name: str, user_id=None):
    api_key = generate_api_key()
    try:
        row = {
            "api_key": api_key,
            "name": name,
            "is_active": True,
            "requests_total": 0,
        }
        if user_id is not None:
            row["user_id"] = user_id
        hashed = {"key_hash": hash_api_key(api_key), "key_last4": api_key[-4:]}
        try:
            supabase_client.table("api_keys").insert({**row, **hashed}).execute()
        except APIError as e:
            if e.code != "PGRST204":  # "no such column": the SQL hasn't been run yet
                raise
            supabase_client.table("api_keys").insert(row).execute()
        return api_key, name
    except Exception as e:
        print("Create key error:", e)
        return None, str(e)


# Every key for the admin page: active ones first, newest first. The full key is
# never included. Raises if Supabase can't be reached, so that can't look like
# "no keys".
def list_api_keys():
    rows = (
        supabase_client.table("api_keys")
        .select("id, user_id, api_key, name, is_active, created_at, last_used, requests_total")
        .order("is_active", desc=True)
        .order("created_at", desc=True)
        .execute()
        .data
    )
    users = supabase_client.table("users").select("id, email").execute().data
    emails = {user["id"]: user["email"] for user in users}
    return [
        {
            "id": row["id"],
            "email": emails.get(row["user_id"]),
            "name": row["name"],
            "preview": f"{row['api_key'][:11]}…{row['api_key'][-4:]}",
            "is_active": bool(row["is_active"]),
            "requests": row["requests_total"] or 0,
            "created": (row["created_at"] or "")[:10],
            "last_used": (row["last_used"] or "")[:10],
        }
        for row in rows
    ]
