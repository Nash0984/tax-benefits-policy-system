"""Write, verify and unpack the archive of one rules jawn release."""

from __future__ import annotations

import gzip
import hashlib
import io
import tarfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from policy_system.read_and_change_rules.rules_jawn_figures import RulesJawnLockError

_PATTERNS = (
    "package.json",
    "rules/**/*.json",
    "catalogs/*.json",
    "rule-engine/*.js",
    "rule-engine/*.py",
    "rule-lookup/*.js",
    "rule-publishing/manifest.js",
)
_ENGINE_DIRS = ("rule-engine/", "rule-lookup/")


def _engine_sha256(tar: tarfile.TarFile) -> str:
    """One hash over the engine files, so a result can name the code that produced it."""
    lines: list[str] = []
    for member in sorted(tar.getmembers(), key=lambda entry: entry.name):
        if member.name.startswith(_ENGINE_DIRS):
            handle = tar.extractfile(member)
            assert handle is not None
            lines.append(f"{hashlib.sha256(handle.read()).hexdigest()} {member.name}\n")
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def write_pack(checkout: Path, out_path: Path) -> dict[str, str]:
    """Pack the files the kernel runs. The same files always give the same bytes."""
    names = sorted(
        {
            path.relative_to(checkout).as_posix()
            for pattern in _PATTERNS
            for path in checkout.glob(pattern)
            if path.is_file() and not path.name.endswith(".test.js")
        }
    )
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name in names:
                data = (checkout / name).read_bytes()
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
    out_path.write_bytes(raw.getvalue())
    with tarfile.open(fileobj=io.BytesIO(raw.getvalue()), mode="r:gz") as tar:
        engine_sha256 = _engine_sha256(tar)
    return {
        "path": out_path.name,
        "sha256": hashlib.sha256(raw.getvalue()).hexdigest(),
        "engine_sha256": engine_sha256,
    }


def unpack_pack(lock: Mapping[str, Any], lock_dir: Path, dest: Path) -> Path:
    """Check the archive against the lock and unpack it into `dest`, which must not exist."""
    info = lock.get("pack")
    if not info:
        raise RulesJawnLockError("The rules jawn lock names no release archive.")
    try:
        data = (lock_dir / info["path"]).read_bytes()
    except OSError as exc:
        raise RulesJawnLockError(f"The release archive cannot be read: {exc}") from exc
    if hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise RulesJawnLockError("The release archive does not match its locked hash.")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member in tar.getmembers():
                path = PurePosixPath(member.name)
                if not member.isfile() or path.is_absolute() or ".." in path.parts:
                    raise RulesJawnLockError(f"Unsafe entry in the release archive: {member.name}")
            if _engine_sha256(tar) != info.get("engine_sha256"):
                raise RulesJawnLockError("The release engine does not match its locked hash.")
            tar.extractall(dest, filter="data")
    except tarfile.TarError as exc:
        raise RulesJawnLockError(f"The release archive is damaged: {exc}") from exc
    return dest
