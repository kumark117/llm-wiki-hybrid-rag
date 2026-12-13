"""Create the `admin` and `user` accounts from APP_ADMIN_PASSWORD / APP_USER_PASSWORD (never overwrites)."""
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(_P(__file__).resolve().parent.parent))  # run from anywhere

import asyncio

from app.config import Settings
from app.db.base import make_engine, make_sessionmaker
from app.db.schema import create_schema
from app.identity.service import ensure_user


async def main() -> None:
    s = Settings()
    if not (s.admin_password and s.user_password):
        raise SystemExit("Set APP_ADMIN_PASSWORD and APP_USER_PASSWORD in backend/.env first.")
    engine = make_engine(s.database_url)
    await create_schema(engine)
    async with make_sessionmaker(engine)() as ses:
        await ensure_user(ses, "admin", s.admin_password.get_secret_value(), "admin")
        await ensure_user(ses, "user", s.user_password.get_secret_value(), "user")
        await ses.commit()
    print("users ready: admin, user")


asyncio.run(main())
