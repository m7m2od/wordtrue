"""People, roles, sessions and the activity log.

With no people set up, Wordtrue trusts this computer and answers only on this computer.
Roles: a viewer reads, an editor changes data and trains, an admin also controls deployments, keys and people.
"""
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time
from collections import deque
from contextvars import ContextVar

from . import db

COOKIE, LIFETIME, INVITE = "wordtrue_session", 7 * 24 * 3600, 3 * 24 * 3600
HOSTS = [h.strip() for h in os.environ.get("WORDTRUE_HOSTS", "").split(",") if h.strip()]
ROLES = ["viewer", "editor", "admin"]
LOCAL = {"id": None, "name": "This computer", "email": "", "role": "admin"}
person = ContextVar("person", default=LOCAL)  # who sent the request we are answering
address = ContextVar("address", default="")
tries, tries_lock = {}, threading.Lock()


def digest(secret):
    """For long random secrets only. Passwords use scrypt."""
    return hashlib.sha256(secret.encode()).hexdigest()


def hash_password(text, salt=None):
    salt = salt or secrets.token_bytes(16)
    made = hashlib.scrypt(text.encode(), salt=salt, n=2 ** 16, r=8, p=2, maxmem=2 ** 28)
    return f"{salt.hex()}${made.hex()}"


NOBODY = "00" * 16 + "$" + "00" * 64


def good_password(text, stored):
    return hmac.compare_digest(hash_password(text, bytes.fromhex(stored.split("$")[0])), stored)


def sso_on():
    return bool(os.environ.get("WORDTRUE_OIDC_ISSUER"))


def required():
    """Sign-in starts when somebody can sign in. Before that only this computer can reach Wordtrue."""
    return sso_on() or bool(db.one("SELECT 1 FROM users WHERE active=1 AND password_hash IS NOT NULL"))


def setup(host):
    """Make the first admin from the settings, then refuse to start open."""
    email, password = os.environ.get("WORDTRUE_EMAIL", "").strip().lower(), os.environ.get("WORDTRUE_PASSWORD", "")
    if (email or password) and not db.one("SELECT 1 FROM users"):
        if password and len(password) < 12:
            raise SystemExit("WORDTRUE_PASSWORD needs 12 characters or more.")
        db.insert("users", id=db.new_id("user"), name="Admin", email=email or "admin", role="admin",
                  password_hash=hash_password(password) if password else None, created=time.time())
    if "*" in HOSTS:
        raise SystemExit("WORDTRUE_HOSTS must list real host names, not *.")
    if (host not in ("127.0.0.1", "localhost", "::1") or HOSTS) and not required():
        raise SystemExit("Set WORDTRUE_EMAIL and WORDTRUE_PASSWORD (12 characters or more) before you let other computers reach Wordtrue.")


def too_many(key, limit):
    """Count one try. True when there were already `limit` tries in the last minute."""
    with tries_lock:  # file requests run in many threads
        if len(tries) > 10000:
            tries.clear()
        seen, now = tries.setdefault(key, deque()), time.time()
        while seen and now - seen[0] > 60:
            seen.popleft()
        if len(seen) >= limit:
            return True
        seen.append(now)
        return False


def check_login(email, password):
    user = db.one("SELECT * FROM users WHERE email=? AND active=1", email.strip().lower())
    # Always do the slow hash, so the answer time does not tell which addresses exist.
    good = good_password(password, user["password_hash"] if user and user["password_hash"] else NOBODY)
    return user if good and user and user["password_hash"] else None


def start_session(user_id):
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM sessions WHERE expires<?", time.time())
    db.insert("sessions", token_hash=digest(token), user_id=user_id, expires=time.time() + LIFETIME)
    db.update("users", user_id, last_seen=time.time())
    return token


def who(token):
    """The person behind a session cookie, or None."""
    user = token and db.one("""SELECT u.id, u.name, u.email, u.role FROM sessions s JOIN users u ON u.id=s.user_id
                               WHERE s.token_hash=? AND s.expires>? AND u.active=1""", digest(token), time.time())
    return user or (None if required() else LOCAL)


def invite(user_id):
    """A link that lets this person choose a password once."""
    token = secrets.token_urlsafe(32)
    db.update("users", user_id, invite_hash=digest(token), invite_expires=time.time() + INVITE)
    return token


def accept(token, password):
    user = db.one("SELECT * FROM users WHERE invite_hash=? AND invite_expires>? AND active=1", digest(token), time.time())
    if user:
        set_password(user["id"], password)
    return user


def set_password(user_id, password):
    db.update("users", user_id, password_hash=hash_password(password), invite_hash=None, invite_expires=None)
    db.run("DELETE FROM sessions WHERE user_id=?", user_id)


def may(role, needed):
    return ROLES.index(role) >= ROLES.index(needed)


def record(action, target="", detail="", by=None):
    """Write one line in the activity log. Nothing in Wordtrue edits or deletes these lines."""
    p = by or person.get()
    db.insert("activity", at=time.time(), user_id=p["id"], who=p["email"] or p["name"], action=action,
              target=target, detail=detail, address=address.get())


if __name__ == "__main__":
    # Locked out? Whoever can run commands on the server can make a new link: python -m wordtrue.auth you@example.com
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m wordtrue.auth EMAIL")
    db.init()
    found = db.one("SELECT * FROM users WHERE email=?", sys.argv[1].strip().lower())
    if not found:
        sys.exit("There is nobody with that email.")
    db.update("users", found["id"], active=1)
    print("Open this path in the browser within 3 days: /app/#join/" + invite(found["id"]))
    record("Made a sign-in link on the server", found["email"], by={"id": None, "email": "", "name": "Server command"})
