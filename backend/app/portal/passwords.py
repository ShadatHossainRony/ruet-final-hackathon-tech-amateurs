import asyncio

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# 19 MB and two rounds, as OWASP recommends for Argon2id.
_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
# Hashing is slow on purpose. Without a limit, many sign-ins at once could stop the events.
_at_most_two = asyncio.Semaphore(2)
_hash_of_nobody = _hasher.hash("nobody has this password")


async def hash_password(password: str) -> str:
    async with _at_most_two:
        return await asyncio.to_thread(_hasher.hash, password)


async def password_is_right(password: str, password_hash: str | None) -> bool:
    """Takes as long for an unknown user (None) as for a known one."""
    async with _at_most_two:
        right = await asyncio.to_thread(_verify, password, password_hash or _hash_of_nobody)
    return right and password_hash is not None


def _verify(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
