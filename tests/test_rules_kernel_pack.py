from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from policy_system.decide_eligibility.kernel.pack import unpack_pack, write_pack
from policy_system.read_and_change_rules.rules_jawn_figures import (
    RULES_JAWN_DIR,
    RulesJawnLockError,
    read_lock,
)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    for name, text in {
        "package.json": "{}",
        "rules/US/snap/a.json": "{}",
        "catalogs/programs.json": "{}",
        "catalogs/generate-catalogs.py": "",
        "rule-engine/rule-book.js": "export {}",
        "rule-engine/rule-book.test.js": "test",
        "rule-lookup/rule-library.js": "export {}",
        "rule-publishing/manifest.js": "export {}",
        "rule-publishing/build-release.js": "no",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_pack_is_repeatable(tmp_path: Path, checkout: Path) -> None:
    a = write_pack(checkout, tmp_path / "a.tar.gz")
    (checkout / "package.json").touch()
    b = write_pack(checkout, tmp_path / "b.tar.gz")
    assert a["sha256"] == b["sha256"]


def test_unpack_holds_runtime_files_only(tmp_path: Path, checkout: Path) -> None:
    info = write_pack(checkout, tmp_path / "pack.tar.gz")
    root = unpack_pack({"pack": info}, tmp_path, tmp_path / "out")
    got = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    assert got == [
        "catalogs/programs.json",
        "package.json",
        "rule-engine/rule-book.js",
        "rule-lookup/rule-library.js",
        "rule-publishing/manifest.js",
        "rules/US/snap/a.json",
    ]
    lines = "".join(
        f"{hashlib.sha256(b'export {}').hexdigest()} {name}\n"
        for name in ("rule-engine/rule-book.js", "rule-lookup/rule-library.js")
    )
    assert info["engine_sha256"] == hashlib.sha256(lines.encode()).hexdigest()


def test_unpack_refuses_hash_mismatch(tmp_path: Path, checkout: Path) -> None:
    info = write_pack(checkout, tmp_path / "pack.tar.gz")
    (tmp_path / "pack.tar.gz").write_bytes(b"changed")
    with pytest.raises(RulesJawnLockError):
        unpack_pack({"pack": info}, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("member", ["../x", "/abs"])
def test_unpack_refuses_path_outside_root(tmp_path: Path, member: str) -> None:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        entry = tarfile.TarInfo(member)
        entry.size = 1
        tar.addfile(entry, io.BytesIO(b"x"))
    (tmp_path / "pack.tar.gz").write_bytes(raw.getvalue())
    info = {"path": "pack.tar.gz", "sha256": hashlib.sha256(raw.getvalue()).hexdigest()}
    with pytest.raises(RulesJawnLockError):
        unpack_pack({"pack": info}, tmp_path, tmp_path / "out")
    assert not (tmp_path / "x").exists()


def test_unpack_without_pack_entry(tmp_path: Path) -> None:
    with pytest.raises(RulesJawnLockError):
        unpack_pack({}, tmp_path, tmp_path / "out")


def test_repository_lock_names_a_matching_pack() -> None:
    lock = read_lock()
    data = (RULES_JAWN_DIR / lock["pack"]["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == lock["pack"]["sha256"]
    assert lock["commit"] == "1826d6a01d961bcfd7597fb4cd83c33ccb74c6fb"


def test_unpack_refuses_engine_hash_mismatch(tmp_path: Path, checkout: Path) -> None:
    info = write_pack(checkout, tmp_path / "pack.tar.gz")
    info["engine_sha256"] = "0" * 64
    with pytest.raises(RulesJawnLockError):
        unpack_pack({"pack": info}, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()
