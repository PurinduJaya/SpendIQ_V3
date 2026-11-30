"""Interim local sign-in (stdlib only) until enterprise SSO is connected. Passwords are scrypt-hashed; sessions are signed, expiring tokens."""
import base64
import hashlib
import hmac
import json
import os
import struct
import time


def hash_password(pw, salt=None):
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(pw, stored):
    try:
        _, s, _ = stored.split("$")
        return hmac.compare_digest(hash_password(pw, base64.b64decode(s)), stored)
    except Exception:
        return False


def make_token(secret, email, ttl=8 * 3600, now=None, org=None, support=False):
    claims = {"e": email, "o": org, "x": int((now or time.time()) + ttl)}
    if support:
        claims["s"] = 1  # platform support session: read-only, one organisation
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return body + "." + hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()


def read_token(secret, token, now=None):
    """Returns the email, or None if the token is malformed, tampered with or expired."""
    c = read_claims(secret, token, now)
    return c["e"] if c else None


def read_claims(secret, token, now=None):
    """Returns {"e": email, "o": organisation} or None."""
    try:
        body, sig = token.split(".")
        if not hmac.compare_digest(sig, hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return d if d["x"] >= (now or time.time()) else None
    except Exception:
        return None


def new_totp_secret():
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def totp(secret, now=None, digits=6, step=30):
    """Six-digit code from an authenticator app (RFC 6238)."""
    s = secret.replace(" ", "").upper()
    h = hmac.new(base64.b32decode(s + "=" * (-len(s) % 8)), struct.pack(">Q", int((time.time() if now is None else now) // step)), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def totp_ok(secret, code, now=None):
    """Accepts the current code and the one either side (clock drift)."""
    code, t = (code or "").strip().replace(" ", ""), (time.time() if now is None else now)
    return any(hmac.compare_digest(totp(secret, t + d * 30), code) for d in (-1, 0, 1))
