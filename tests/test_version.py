"""Release-hygiene tests: the version must agree everywhere it appears.

The version lives in pyproject.toml (what pip installs) and in
ops_automation.__version__ (what the code reports). They drifted apart
easily when bumped by hand, so these tests fail if a bump touches only
one of them, or if the changelog forgets the current release.
"""

import re
import tomllib
import unittest
from pathlib import Path

from ops_automation import __version__

ROOT = Path(__file__).resolve().parent.parent


def pyproject_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


class VersionConsistencyTests(unittest.TestCase):
    def test_package_version_matches_pyproject(self):
        self.assertEqual(__version__, pyproject_version())

    def test_version_is_semver_shaped(self):
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")

    def test_changelog_has_entry_for_current_version(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        heading = re.compile(rf"^## \[{re.escape(__version__)}\] - \d{{4}}-\d{{2}}-\d{{2}}$", re.MULTILINE)
        self.assertRegex(changelog, heading)


if __name__ == "__main__":
    unittest.main()
