"""Daily free limits, the owner bypass, and anonymous story feedback.

Counts live in SQLite next to the ban list (the Fly volume), so a restart or a
deploy doesn't reset them. Each limit is a fixed 24-hour window that starts at
the first counted request.
"""

import hmac
import ipaddress
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date

log = logging.getLogger("mistai")

# --- The numbers to change ---------------------------------------------------
# Each can also be overridden by an environment variable of the same name.
DAILY_MESSAGE_LIMIT = int(os.getenv("DAILY_MESSAGE_LIMIT", "400"))  # per browser
# Requests with no browser ID (/api/chat, extensions), per IP.
ANON_MESSAGE_LIMIT = int(os.getenv("ANON_MESSAGE_LIMIT", str(DAILY_MESSAGE_LIMIT)))
IP_MESSAGE_LIMIT = int(os.getenv("IP_MESSAGE_LIMIT", "4000"))  # everyone on one IP
TAVILY_DAILY_LIMIT = int(os.getenv("TAVILY_DAILY_LIMIT", "100"))  # /tavily, per IP
WINDOW_SECS = 24 * 60 * 60

FEEDBACK_MAX_CHARS = 1000
FEEDBACK_PER_BROWSER = 3  # per 24 hours
FEEDBACK_PER_IP = 20  # per 24 hours; a school shares one IP
FEEDBACK_MAX_ROWS = 5000  # stops a flood from filling the disk

OWNER_HEADER = "X-Mist-Owner"
_TOKEN_RX = re.compile(r"[A-Za-z0-9-]{8,64}")


def client_ip(request) -> str:
    """The address Fly's proxy saw. Never one the client put in the body.

    Takes the LAST value: a client can send "Fly_Client_IP", which the web
    server may merge into this header ahead of the one Fly adds."""
    seen = request.headers.get("Fly-Client-IP", "").split(",")[-1].strip()
    try:
        return str(ipaddress.ip_address(seen))
    except ValueError:
        return request.remote_addr or "unknown"


def _ip_group(ip: str) -> str:
    """One IPv6 user can rotate through a whole /64, so count the /64."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return ip


def is_owner(request) -> bool:
    """True when the request carries the owner secret. Off unless one is set."""
    secret = os.getenv("MISTAI_OWNER_SECRET", "").strip()
    if len(secret) < 16:
        return False
    sent = request.headers.get(OWNER_HEADER, "")
    return hmac.compare_digest(sent.encode(), secret.encode())


def message_buckets(ip: str, token=None):
    """[(key, limit)] that one AI message is charged to."""
    group = _ip_group(ip)
    if isinstance(token, str) and _TOKEN_RX.fullmatch(token):
        own = (f"msg:browser:{token}", DAILY_MESSAGE_LIMIT)
    else:
        own = (f"msg:anon:{group}", ANON_MESSAGE_LIMIT)
    return [own, (f"msg:ip:{group}", IP_MESSAGE_LIMIT)]


def tavily_buckets(ip: str):
    return [(f"tavily:{_ip_group(ip)}", TAVILY_DAILY_LIMIT)]


def wait_text(seconds: float) -> str:
    minutes = max(1, int(seconds + 59) // 60)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours}h {minutes}m"
    return f"{hours}h" if hours else f"{minutes}m"


class Store:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()  # one gunicorn worker, so this is enough
        self._ready = False

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        if not self._ready:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS usage "
                "(key TEXT PRIMARY KEY, window_start REAL, count INTEGER)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS feedback "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, text TEXT)"
            )
            conn.commit()
            self._ready = True
        return conn

    def reserve(self, buckets, now=None):
        """Charges one use to every bucket, or to none of them.

        Returns (reservation, None) when allowed, else (None, block) where block
        is {"key", "limit", "reset_at"}. Fails open if the database is broken.
        """
        now = time.time() if now is None else now
        try:
            with self._lock, closing(self._connect()) as conn, conn:
                conn.execute(
                    "DELETE FROM usage WHERE window_start <= ?", (now - WINDOW_SECS,)
                )
                rows, block = [], None
                for key, limit in buckets:
                    row = conn.execute(
                        "SELECT window_start, count FROM usage WHERE key=?", (key,)
                    ).fetchone()
                    start, count = row or (now, 0)
                    reset_at = start + WINDOW_SECS
                    if count >= limit and (not block or reset_at > block["reset_at"]):
                        block = {"key": key, "limit": limit, "reset_at": reset_at}
                    rows.append((key, start, count + 1))
                if block:
                    return None, block
                conn.executemany("INSERT OR REPLACE INTO usage VALUES (?, ?, ?)", rows)
                return [(key, start) for key, start, _ in rows], None
        except sqlite3.Error as e:
            log.warning(f"⚠️ Usage limit unavailable, allowing request: {e}")
            return [], None

    def refund(self, reservation):
        """Gives a failed request its use back. Safe to call twice."""
        if not reservation:
            return
        try:
            with self._lock, closing(self._connect()) as conn, conn:
                # window_start must match, so a newer window is never reduced.
                conn.executemany(
                    "UPDATE usage SET count = count - 1 "
                    "WHERE key=? AND window_start=? AND count > 0",
                    reservation,
                )
            reservation.clear()
        except sqlite3.Error as e:
            log.warning(f"⚠️ Usage refund failed: {e}")

    def _active(self, conn, now):
        """{key: (window_start, count)} for windows still running."""
        rows = conn.execute(
            "SELECT key, window_start, count FROM usage WHERE window_start > ?",
            (now - WINDOW_SECS,),
        )
        return {key: (start, count) for key, start, count in rows}

    def remaining(self, buckets, now=None):
        """What one more message would see, without charging anything."""
        now = time.time() if now is None else now
        with self._lock, closing(self._connect()) as conn:
            active = self._active(conn, now)
        left = [(limit - active.get(key, (0, 0))[1], key) for key, limit in buckets]
        fewest, key = min(left)
        start = active.get(key, (None, 0))[0]
        return {
            "limit": buckets[0][1],
            "left": max(0, min(fewest, buckets[0][1])),
            "reset_at": int(start + WINDOW_SECS) if start else None,
        }

    def summary(self, top=25, now=None):
        """Usage in the running 24-hour windows, for the admin page."""
        now = time.time() if now is None else now
        with self._lock, closing(self._connect()) as conn:
            active = self._active(conn, now)
        kinds = {
            "msg:browser:": ("Browser", DAILY_MESSAGE_LIMIT),
            "msg:anon:": ("No browser ID", ANON_MESSAGE_LIMIT),
            "msg:ip:": ("Network", IP_MESSAGE_LIMIT),
            "tavily:": ("Web search API", TAVILY_DAILY_LIMIT),
        }
        rows = []
        for key, (start, count) in active.items():
            for prefix, (kind, limit) in kinds.items():
                if key.startswith(prefix) and count > 0:
                    who = key[len(prefix):]
                    rows.append({
                        "kind": kind,
                        "who": who[:8] + "…" if kind == "Browser" else who,
                        "used": count,
                        "limit": limit,
                        "resets_in": wait_text(start + WINDOW_SECS - now),
                    })
        rows.sort(key=lambda r: r["used"], reverse=True)
        return {
            # Every message is charged to its network, so this counts each once.
            "messages": sum(r["used"] for r in rows if r["kind"] == "Network"),
            "browsers": sum(r["kind"] == "Browser" for r in rows),
            "searches": sum(r["used"] for r in rows if r["kind"] == "Web search API"),
            "at_limit": sum(r["used"] >= r["limit"] for r in rows),
            "rows": rows[:top],
        }

    def delete_feedback(self, feedback_id: int):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM feedback WHERE id=?", (feedback_id,))

    def add_feedback(self, text: str) -> bool:
        """Stores only the text and the date. False when the table is full."""
        with self._lock, closing(self._connect()) as conn, conn:
            count = conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
            if count >= FEEDBACK_MAX_ROWS:
                return False
            conn.execute(
                "INSERT INTO feedback (day, text) VALUES (?, ?)",
                (date.today().isoformat(), text),
            )
            return True

    def list_feedback(self):
        with self._lock, closing(self._connect()) as conn:
            return conn.execute(
                "SELECT id, day, text FROM feedback ORDER BY id DESC"
            ).fetchall()


# Feedback throttling stays in memory on purpose: nothing that links a person to
# what they wrote is ever written to disk.
_feedback_hits = {}
_feedback_lock = threading.Lock()


def feedback_allowed(ip: str, token=None, now=None) -> bool:
    now = time.time() if now is None else now
    buckets = [(f"ip:{_ip_group(ip)}", FEEDBACK_PER_IP)]
    if isinstance(token, str) and _TOKEN_RX.fullmatch(token):
        buckets.append((f"browser:{token}", FEEDBACK_PER_BROWSER))
    with _feedback_lock:
        for key in list(_feedback_hits):
            _feedback_hits[key] = [t for t in _feedback_hits[key] if t > now - WINDOW_SECS]
            if not _feedback_hits[key]:
                del _feedback_hits[key]
        if any(len(_feedback_hits.get(k, ())) >= limit for k, limit in buckets):
            return False
        for key, _ in buckets:
            _feedback_hits.setdefault(key, []).append(now)
        return True
