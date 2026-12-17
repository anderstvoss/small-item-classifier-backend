"""Optional artifact integrity checks for trained model/profile pairs."""
import hashlib
from pathlib import Path
import re


def model_digest(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_model_digest(path, expected):
    if expected is None:
        return  # Older exported models are still supported.
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("invalid model SHA-256 fingerprint")
    if model_digest(path) != expected:
        raise ValueError("model fingerprint mismatch; artifact differs from trained profile")
