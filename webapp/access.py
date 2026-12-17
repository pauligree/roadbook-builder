"""
access.py — checks the login that Cloudflare Access did in front of the app.

Access puts a signed token in the `Cf-Access-Jwt-Assertion` header of every request it lets
through. The app verifies it itself (signature against the team's public keys, expiry, issuer and
this application's audience tag), so anyone who reaches the server without going through Access —
the origin's IP, a misconfigured proxy, a copy of the setup on a new server — gets 401 and nothing else.

Configuration (environment):
    ROADBOOK_ACCESS_TEAM   Cloudflare Zero Trust team name (the `demade` in demade.cloudflareaccess.com)
    ROADBOOK_ACCESS_AUD    the application's Audience (AUD) tag, Access > Applications > Overview
    ROADBOOK_ALLOW_NO_AUTH=1   explicit opt-out, for a trusted network or local tests only

Off on loopback (local use). When the app listens on anything else (a container) and neither the
two values nor the opt-out are set, it refuses to start: forgetting to configure must not mean "open".
"""
import os
import sys

import jwt  # PyJWT
from jwt import PyJWKClient

HEADER = "cf-access-jwt-assertion"
PUBLIC_PATHS = {"/api/health"}  # liveness only, reveals nothing
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class AccessError(Exception):
    pass


class Verifier:
    def __init__(self, team: str, aud: str, jwks_url: str | None = None, key_getter=None):
        self.issuer = f"https://{team}.cloudflareaccess.com"
        self.aud = aud
        url = jwks_url or f"{self.issuer}/cdn-cgi/access/certs"
        # keys are cached for an hour; an unknown key id triggers a refresh (PyJWKClient)
        self._keys = key_getter or PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5).get_signing_key_from_jwt

    def verify(self, token: str) -> dict:
        """The token's claims, or AccessError."""
        try:
            key = self._keys(token)
            return jwt.decode(
                token, key.key if hasattr(key, "key") else key, algorithms=["RS256"],
                audience=self.aud, issuer=self.issuer,
                options={"require": ["exp", "iat", "aud", "iss"]})
        except Exception as e:  # bad signature, expired, wrong audience, unreachable keys ...
            raise AccessError(type(e).__name__) from e


def from_env(listen_host: str):
    """A Verifier when Access is configured; None when auth is off (loopback or explicit opt-out).
    Exits with a clear message when the app would otherwise be open to the network."""
    team = os.environ.get("ROADBOOK_ACCESS_TEAM", "").strip()
    aud = os.environ.get("ROADBOOK_ACCESS_AUD", "").strip()
    if team and aud:
        return Verifier(team, aud, os.environ.get("ROADBOOK_ACCESS_JWKS_URL") or None)
    if team or aud:
        sys.exit("ROADBOOK_ACCESS_TEAM and ROADBOOK_ACCESS_AUD must both be set (see webapp/access.py).")
    if listen_host in LOOPBACK or os.environ.get("ROADBOOK_ALLOW_NO_AUTH") == "1":
        return None
    sys.exit("Refusing to start: the app listens on %s without a login in front of it. Set "
             "ROADBOOK_ACCESS_TEAM and ROADBOOK_ACCESS_AUD (Cloudflare Access), or ROADBOOK_ALLOW_NO_AUTH=1 "
             "if you know the network is trusted." % listen_host)
