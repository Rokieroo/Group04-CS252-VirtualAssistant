"""Argon2id passwords and revocable, hashed opaque bearer sessions."""

import asyncio
import hashlib

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# OWASP Password Storage Cheat Sheet minimum for Argon2id: m=19 MiB, t=2, p=1 (#233).
# Single-lane parallelism avoids 4x thread contention under concurrent logins while
# existing $argon2id$ hashes created with stronger parameters still verify cleanly.
ARGON2_TIME_COST = 2
ARGON2_MEMORY_COST = 19456  # KiB (19 MiB)
ARGON2_PARALLELISM = 1

_hasher = PasswordHasher(
    time_cost=ARGON2_TIME_COST,
    memory_cost=ARGON2_MEMORY_COST,
    parallelism=ARGON2_PARALLELISM,
)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    return _hasher.check_needs_rehash(stored)


async def hash_password_async(password: str) -> str:
    """Hash a password off the asyncio event loop."""
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, stored: str) -> bool:
    """Verify a password off the asyncio event loop."""
    return await asyncio.to_thread(verify_password, password, stored)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
