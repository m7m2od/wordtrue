"""One shared password for the dashboard. Without a password, Rawi answers only on this computer."""
import hashlib
import hmac
import os
import secrets
import time
from collections import deque

from . import db

COOKIE, LIFETIME = "rawi_session", 7 * 24 * 3600
HOSTS = [h.strip() for h in os.environ.get("RAWI_HOSTS", "").split(",") if h.strip()]
failures = deque(maxlen=10)


def password():
    return os.environ.get("RAWI_PASSWORD", "")


def check_settings(host):
    open_to_others = host not in ("127.0.0.1", "localhost", "::1") or bool(HOSTS)
    if open_to_others and len(password()) < 12:
        raise SystemExit("Set RAWI_PASSWORD (12 characters or more) before you let other computers reach Rawi.")
    if "*" in HOSTS:
        raise SystemExit("RAWI_HOSTS must list real host names, not *.")


def _sign(expires):
    path = db.DATA / "session.key"
    if not path.exists():
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    # The password is part of the key, so a new password signs everybody out.
    return hmac.new((path.read_text() + password()).encode(), str(expires).encode(), hashlib.sha256).hexdigest()


def new_session():
    expires = int(time.time()) + LIFETIME
    return f"{expires}.{_sign(expires)}"


def signed_in(cookie):
    if not password():
        return True
    expires, _, mark = (cookie or "").partition(".")
    return expires.isascii() and expires.isdigit() and int(expires) > time.time() and hmac.compare_digest(mark.encode(), _sign(expires).encode())


def try_password(given):
    """True, False, or None when there were 10 wrong tries in the last minute."""
    if len(failures) == failures.maxlen and time.time() - failures[0] < 60:
        return None
    if password() and hmac.compare_digest(given.encode(), password().encode()):
        return True
    failures.append(time.time())
    return False
