from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from policy_system.settings import REPO_ROOT_DIR, find_project_root


class ProjectRootLookupTests(unittest.TestCase):
    def test_checkout_layout_uses_the_folder_two_levels_above_the_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package_dir = root / "src" / "policy_system"
            package_dir.mkdir(parents=True)
            (root / "migrations").mkdir()
            self.assertEqual(find_project_root(package_dir, Path("/elsewhere")), root)

    def test_regular_install_uses_the_working_folder_that_holds_migrations(self) -> None:
        # pip install . puts the package in site-packages, as on the Render service.
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp) / "checkout"
            (checkout / "migrations").mkdir(parents=True)
            package_dir = Path(tmp) / "venv" / "lib" / "python3.11" / "site-packages" / "policy_system"
            package_dir.mkdir(parents=True)
            self.assertEqual(find_project_root(package_dir, checkout), checkout)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "migrations").is_dir(),
        "runs only from a source checkout, which holds migrations/",
    )
    def test_this_checkout_finds_the_seed_migration(self) -> None:
        self.assertTrue((REPO_ROOT_DIR / "migrations" / "002_seed_programs.sql").is_file())


if __name__ == "__main__":
    unittest.main()
