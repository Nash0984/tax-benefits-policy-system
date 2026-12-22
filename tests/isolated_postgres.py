"""Starts a throwaway PostgreSQL cluster on a private socket for one test."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest


def postgres_subprocess_env() -> dict[str, str]:
    """Return a clean environment for PostgreSQL server tools without inherited LD_LIBRARY_PATH."""
    return {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}


@contextmanager
def isolated_postgres(
    prefix: str, skip_reason: str, *, user: str = "rules_test", port: int = 55449
) -> Iterator[psycopg.Connection]:
    """Yields an autocommit connection to a new cluster and stops the cluster afterwards.

    The test is skipped when the PostgreSQL server tools are not installed.
    """
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip(skip_reason)
    pg_env = postgres_subprocess_env()
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        root = Path(temporary)
        data = root / "data"
        subprocess.run(
            [initdb, "-D", str(data), "-U", user, "--auth-local=trust",
             "--auth-host=reject", "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True, env=pg_env,
        )
        subprocess.run(
            [pg_ctl, "-D", str(data), "-l", str(root / "server.log"),
             "-o", f"-F -k {root} -p {port} -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, env=pg_env,
        )
        try:
            with psycopg.connect(
                host=str(root), port=port, dbname="postgres", user=user, autocommit=True,
            ) as connection:
                yield connection
        finally:
            subprocess.run(
                [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True, env=pg_env,
            )
