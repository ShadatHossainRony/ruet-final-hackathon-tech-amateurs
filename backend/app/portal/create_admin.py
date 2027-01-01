"""Creates an admin, or gives an admin a new password.

python -m app.portal.create_admin admin@example.com "Full Name"

The password comes from ADMIN_PASSWORD, or the command asks for it.
"""

import argparse
import asyncio
import os
import sys
from getpass import getpass

from sqlalchemy import delete, func, select

from app.db.models import Session, User
from app.db.session import engine, new_session
from app.portal.passwords import hash_password


async def create_admin(email: str, name: str, password: str) -> None:
    if len(password) < 10:
        sys.exit("The password needs at least 10 characters.")
    email = email.strip().lower()
    async with new_session.begin() as db:
        user = await db.scalar(select(User).where(func.lower(User.email) == email))
        if user is None:
            user = User(email=email, role="ADMIN", status="APPROVED")
            db.add(user)
        elif user.role != "ADMIN":
            sys.exit("This email belongs to a bank officer.")
        else:
            await db.execute(delete(Session).where(Session.user_id == user.id))
        user.name = name
        user.password_hash = await hash_password(password)
    print(f"{email} can sign in as admin.")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("email")
    parser.add_argument("name")
    arguments = parser.parse_args()
    password = os.environ.get("ADMIN_PASSWORD") or getpass("Password: ")
    try:
        await create_admin(arguments.email, arguments.name, password)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
