"""Pre-deploy guard for Alembic migration state.

Checks (run from backend/):
  1. Every migration file under migrations/versions is tracked by git.
     A revision that was applied to a database but never committed cannot be
     rebuilt from a clean checkout (deploys, CI, teammates).
  2. The migration graph has exactly one head.
  3. With --db: the database's current revision equals that head.

Usage:
  uv run python scripts/check_migrations.py            # checks 1 and 2
  uv run python scripts/check_migrations.py --db       # also check 3 (uses DATABASE_URL)
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
VERSIONS_DIR = BACKEND_DIR / "migrations" / "versions"


def untracked_migration_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "--", str(VERSIONS_DIR)],
            cwd=BACKEND_DIR,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        # Not a git checkout (e.g. inside a Docker image): nothing to compare against.
        return []
    return [line for line in out.splitlines() if line.endswith(".py")]


def alembic_heads() -> list[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return list(ScriptDirectory.from_config(cfg).get_heads())


def database_revisions() -> set[str]:
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.core.config import get_settings

    engine = create_engine(get_settings().database_url, connect_args={"prepare_threshold": None})
    try:
        with engine.connect() as conn:
            return set(MigrationContext.configure(conn).get_current_heads())
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", action="store_true", help="also compare the database revision with the head")
    args = parser.parse_args()

    errors: list[str] = []

    untracked = untracked_migration_files()
    if untracked:
        errors.append(
            "Untracked migration files (commit them before deploying):\n  " + "\n  ".join(untracked)
        )

    heads = alembic_heads()
    if len(heads) != 1:
        errors.append(f"Expected exactly one Alembic head, found {len(heads)}: {heads}")

    if args.db and len(heads) == 1:
        current = database_revisions()
        if current != {heads[0]}:
            errors.append(f"Database revision {sorted(current) or ['<none>']} != code head {heads[0]}")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"OK: single head {heads[0]}" + (" and database is at head" if args.db else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
