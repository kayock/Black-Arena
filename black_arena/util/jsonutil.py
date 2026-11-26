"""Small shared utilities: canonical JSON, ids, time."""

import json
import hashlib
import secrets
import datetime


def canonical_json(obj) -> str:
    """Deterministic JSON serialization used for hashing and storage."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def canonical_hash(obj) -> str:
    return sha256_hex(canonical_json(obj))


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


GENESIS_HASH = "0" * 64


def truncate(text: str, limit: int, marker: str = "…[truncated]") -> str:
    if limit <= 0 or text is None or len(text) <= limit:
        return text
    return text[: max(0, limit - len(marker))] + marker
