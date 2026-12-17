#!/usr/bin/env python3
"""Offline check of webapp/access.py: builds Cloudflare-Access-style tokens with a throw-away key
and makes sure only the right ones pass. Run from the project root: python scripts/check_access.py
(exit 1 on a failure)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from webapp.access import AccessError, Verifier

TEAM, AUD = "demo", "a" * 64
ISS = f"https://{TEAM}.cloudflareaccess.com"
good_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
now = int(time.time())


def token(key=good_key, **over):
    claims = dict(iss=ISS, aud=[AUD], iat=now, exp=now + 600, email="a@example.org", sub="u1")
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


v = Verifier(TEAM, AUD, key_getter=lambda tok: good_key.public_key())
cases = [
    ("valid", token(), True),
    ("audience as a string", token(aud=AUD), True),
    ("wrong audience", token(aud=["b" * 64]), False),
    ("wrong issuer", token(iss="https://evil.cloudflareaccess.com"), False),
    ("expired", token(exp=now - 10, iat=now - 600), False),
    ("no expiry", token(exp=None), False),
    ("signed with another key", token(key=other_key), False),
    ("garbage", "not.a.token", False),
    ("empty", "", False),
    ("alg none", jwt.encode(dict(iss=ISS, aud=[AUD], iat=now, exp=now + 600), None, algorithm="none"), False),
]
bad = 0
for name, tok, ok in cases:
    try:
        claims = v.verify(tok)
        passed = ok and claims.get("email") == "a@example.org"
    except AccessError:
        passed = not ok
    print(("ok   " if passed else "FAIL ") + name)
    bad += not passed
print("access ok" if not bad else f"{bad} failure(s)")
sys.exit(1 if bad else 0)
