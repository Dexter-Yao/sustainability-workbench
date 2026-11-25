# ABOUTME(en): Derives agent-facing handles without exposing report keys or filesystem paths.
from hashlib import sha256


def reference(kind: str, key: str) -> str:
    """Derive an opaque handle; callers still resolve it against the current revision."""
    digest = sha256(f"{kind}:{key}".encode()).hexdigest()
    return f"{kind}-{digest[:16]}"
