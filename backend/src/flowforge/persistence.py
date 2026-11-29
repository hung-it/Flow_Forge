from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
POSTGRES_INTEGER_MAX = 2**31 - 1
POSTGRES_BIGINT_MAX = 2**63 - 1


def integer_at_most(value: int, *, maximum: int) -> int:
    if value > maximum:
        raise ValueError(f"Value must be at most {maximum}")
    return value


def postgres_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text must not contain NUL")
    value.encode("utf-8")
    return value


async def check_database(engine: AsyncEngine) -> bool:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    expected = ScriptDirectory.from_config(config).get_current_head()
    async with engine.connect() as connection:
        current = await connection.scalar(text("SELECT version_num FROM alembic_version"))
    return bool(current == expected)
