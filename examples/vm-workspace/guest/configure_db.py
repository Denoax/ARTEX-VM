#!/usr/bin/env python3
"""Create a guest-local ARTEX PostgreSQL role, database, and private config."""

from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import sys


def pg(*args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["runuser", "-u", "postgres", "--", *args],
        input=input_text,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def quote_sql(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> None:
    if os.geteuid() != 0 or len(sys.argv) != 3:
        raise RuntimeError("run as root with <postgres-port> <admin-user>")
    port = int(sys.argv[1])
    if not 1 <= port <= 65535:
        raise RuntimeError("invalid PostgreSQL port")
    account = pwd.getpwnam(sys.argv[2])
    config_path = Path("/opt/artex/config.json")
    if config_path.is_symlink():
        raise RuntimeError("refusing a symlinked ARTEX config")
    if config_path.exists():
        config = json.loads(config_path.read_text())
        if not isinstance(config, dict):
            raise RuntimeError("existing ARTEX config is invalid")
        db = config.get("database", {})
        if not isinstance(db, dict) or db.get("dsn"):
            raise RuntimeError("existing ARTEX config uses an unsupported database form")
        password = db.get("password")
        if not isinstance(password, str) or not password:
            password = secrets.token_urlsafe(36)
    else:
        config = {}
        password = secrets.token_urlsafe(36)

    exists = pg("psql", "-X", "-qAt", "-p", str(port), "-d", "postgres", "-c", "SELECT 1 FROM pg_roles WHERE rolname='artex'")
    verb = "ALTER ROLE" if exists == "1" else "CREATE ROLE"
    sql = f"{verb} artex LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {quote_sql(password)};\n"
    pg("psql", "-X", "-q", "-p", str(port), "-v", "ON_ERROR_STOP=1", "-d", "postgres", input_text=sql)
    database_exists = pg("psql", "-X", "-qAt", "-p", str(port), "-d", "postgres", "-c", "SELECT 1 FROM pg_database WHERE datname='artex'")
    if database_exists != "1":
        pg("createdb", "-p", str(port), "--owner=artex", "artex")

    test_env = dict(os.environ, PGPASSWORD=password, PGCONNECT_TIMEOUT="5")
    check = subprocess.run(
        ["psql", "-X", "-qAt", "-h", "127.0.0.1", "-p", str(port), "-U", "artex", "-d", "artex", "-c", "SELECT 1"],
        env=test_env,
        capture_output=True,
        text=True,
    )
    if check.returncode != 0 or check.stdout.strip() != "1":
        raise RuntimeError("guest-local ARTEX database login failed")

    config["database"] = {
        "host": "127.0.0.1",
        "port": port,
        "user": "artex",
        "password": password,
        "dbname": "artex",
        "sslmode": "disable",
    }
    config.setdefault("skill_dir", "/opt/artex/skills")
    temp = config_path.with_name(".config.json.new")
    if temp.exists() or temp.is_symlink():
        raise RuntimeError("temporary ARTEX config already exists")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(config, stream, indent=2)
            stream.write("\n")
        os.chown(temp, account.pw_uid, account.pw_gid)
        os.replace(temp, config_path)
    finally:
        temp.unlink(missing_ok=True)
    print("Guest-local ARTEX database and private config are ready")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, json.JSONDecodeError, RuntimeError, subprocess.CalledProcessError) as exc:
        # PostgreSQL stderr can include SQL. Never print it because SQL holds a
        # newly generated database password.
        print("Guest database setup failed; inspect PostgreSQL status locally", file=sys.stderr)
        sys.exit(1)
