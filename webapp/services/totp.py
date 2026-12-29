"""Time-based one-time codes (RFC 6238), compatible with common authenticator apps."""
import base64
import hashlib
import hmac
import secrets
import struct
import time

STEP = 30


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_at(secret, step):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def verify(secret, code, last_step=0, now=None):
    """Return the time step that matched, or None. A step cannot be used twice."""
    code = "".join(str(code).split())
    current = int((now or time.time()) // STEP)
    for step in (current - 1, current, current + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None


def uri(secret, email):
    from urllib.parse import quote
    return f"otpauth://totp/{quote('Brains & Brawn:' + email)}?secret={secret}&issuer={quote('Brains & Brawn')}"
