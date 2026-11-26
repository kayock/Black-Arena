"""Signed game-event envelopes for laboratory federation (Phase 7).

Laboratories exchange ONLY narrow, signed game messages: match events,
scenario packages, and score checkpoints. An envelope grants no access to the
sender's operating system, inference administration, credentials, or private
model files — receivers verify the HMAC, the sequence, and the chain before
accepting anything. HMAC-SHA256 with a per-pairing shared secret (stdlib only);
the offline exchange uses the same envelope format.

Any hash mismatch voids the transferred match, exactly as local logs do.
"""

import hashlib
import hmac
import secrets

from ..util.jsonutil import canonical_json, now_iso, GENESIS_HASH


def new_lab_id() -> str:
    return f"lab_{secrets.token_hex(4)}"


def new_pairing_secret() -> str:
    return secrets.token_hex(32)


def _mac(envelope: dict, secret: str) -> str:
    body = {k: v for k, v in envelope.items() if k != "hmac"}
    return hmac.new(secret.encode(), canonical_json(body).encode(),
                    hashlib.sha256).hexdigest()


def make_envelope(lab_id: str, match_id: str, seq: int, etype: str,
                  payload: dict, prev_hash: str, secret: str) -> dict:
    env = {
        "v": 1,
        "lab_id": lab_id,
        "match_id": match_id,
        "seq": int(seq),
        "type": etype,
        "ts": now_iso(),
        "payload": payload or {},
        "prev_env_hash": prev_hash,
    }
    # env_hash covers the stable fields (it excludes itself); the HMAC then
    # covers everything including env_hash, so tampering breaks both.
    env["env_hash"] = hashlib.sha256(
        canonical_json({k: v for k, v in env.items()
                        if k not in ("env_hash", "hmac")}).encode()).hexdigest()
    env["hmac"] = _mac(env, secret)
    return env


def verify_envelope(envelope: dict, secret: str) -> tuple:
    """Returns (ok, reason)."""
    if not isinstance(envelope, dict) or envelope.get("v") != 1:
        return False, "unsupported envelope version"
    required = ("lab_id", "match_id", "seq", "type", "payload", "prev_env_hash",
                "env_hash", "hmac")
    for k in required:
        if k not in envelope:
            return False, f"missing field '{k}'"
    body = {k: v for k, v in envelope.items() if k != "hmac"}
    expect_hash = hashlib.sha256(canonical_json(
        {k: v for k, v in envelope.items() if k not in ("env_hash", "hmac")}).encode()).hexdigest()
    if not hmac.compare_digest(envelope["env_hash"], expect_hash):
        return False, "envelope hash mismatch"
    if not hmac.compare_digest(envelope["hmac"], _mac(body, secret)):
        return False, "signature mismatch — envelope not from the paired laboratory"
    return True, ""


def genesis_prev() -> str:
    return GENESIS_HASH
