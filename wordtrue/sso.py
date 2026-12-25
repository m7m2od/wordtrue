"""Company sign-in with OpenID Connect (Google, Microsoft Entra, Okta and others).

Wordtrue never creates people from here: an admin adds the email first.
"""
import base64
import hashlib
import os
import secrets
import time
from functools import cache
from urllib.parse import urlencode

import httpx
import jwt

waiting = {}  # state -> (nonce, verifier, time). shortcut: in memory, so sign-in must end on the server where it started


class Refused(Exception):
    pass


@cache
def provider():
    issuer = os.environ["WORDTRUE_OIDC_ISSUER"].rstrip("/")
    found = httpx.get(issuer + "/.well-known/openid-configuration", timeout=10).raise_for_status().json()
    if found["issuer"].rstrip("/") != issuer:
        raise Refused("The company sign-in service gave another name than WORDTRUE_OIDC_ISSUER.")
    return found


@cache
def keys(url):
    return jwt.PyJWKClient(url)


def start(redirect):
    for old in [s for s, w in waiting.items() if time.time() - w[2] > 600]:
        waiting.pop(old, None)
    if len(waiting) > 1000:
        raise Refused("Too many sign-ins at once. Try again in a minute.")
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    waiting[state] = nonce, verifier, time.time()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return state, provider()["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code", "client_id": os.environ["WORDTRUE_OIDC_CLIENT_ID"], "redirect_uri": redirect, "scope": "openid email profile",
        "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"})


def finish(state, cookie, code, redirect):
    """Return the checked email address."""
    found = waiting.pop(state, None)
    if not found or not cookie or not secrets.compare_digest(state.encode(), cookie.encode()) or time.time() - found[2] > 600:
        raise Refused("This sign-in is too old or began in another browser. Start again.")
    nonce, verifier, _ = found
    client = os.environ["WORDTRUE_OIDC_CLIENT_ID"]
    r = httpx.post(provider()["token_endpoint"], timeout=10, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "client_id": client,
        "client_secret": os.environ.get("WORDTRUE_OIDC_CLIENT_SECRET", ""), "code_verifier": verifier})
    if r.status_code != 200:
        raise Refused("The company sign-in service refused this sign-in.")
    try:
        token = r.json()["id_token"]
        claims = jwt.decode(token, keys(provider()["jwks_uri"]).get_signing_key_from_jwt(token).key, algorithms=["RS256", "ES256"],
                            audience=client, issuer=provider()["issuer"], options={"require": ["exp", "iat", "aud", "iss", "sub"]})
    except (jwt.PyJWTError, KeyError, ValueError) as e:
        raise Refused("The answer from the company sign-in service is not valid.") from e
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise Refused("The answer from the company sign-in service is not valid.")
    # Some services let people type any address. WORDTRUE_OIDC_TRUST_EMAIL=1 is only for a service your company controls.
    if claims.get("email_verified") is not True and os.environ.get("WORDTRUE_OIDC_TRUST_EMAIL") != "1":
        raise Refused("The company sign-in service did not confirm this email address.")
    if not claims.get("email"):
        raise Refused("The company sign-in service did not send an email address.")
    return claims["email"].strip().lower()
