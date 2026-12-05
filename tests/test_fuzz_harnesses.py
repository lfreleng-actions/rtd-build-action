# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Replay the fuzz harness seeds and prove each oracle can fail.

Runs without Atheris: every harness keeps its checks in plain functions
and imports Atheris only when it starts fuzzing.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# The harnesses run as scripts, so they are imported from tests/ itself.
import fuzz_gerrit_urls as urls  # noqa: E402  # pyright: ignore[reportImplicitRelativeImport]
import fuzz_rtd_naming as naming  # noqa: E402  # pyright: ignore[reportImplicitRelativeImport]
import fuzz_version_checks as versions  # noqa: E402  # pyright: ignore[reportImplicitRelativeImport]

from lib.rtd_client import ReadTheDocsError  # noqa: E402 - path set above
from lib.rtd_naming import NamingError  # noqa: E402 - path set above

HARNESSES: tuple[tuple[str, tuple[bytes, ...], Callable[[bytes], None]], ...] = (
    (naming.__file__, naming.SEEDS, naming.test_one_input),
    (urls.__file__, urls.SEEDS, urls.test_one_input),
    (versions.__file__, versions.SEEDS, versions.test_one_input),
)

ONAP_CHANGE = "https://gerrit.onap.org/r/c/cps/+/1"


class ReplaySeeds(unittest.TestCase):
    """Every seed holds against the code as it stands."""

    def test_replays_every_seed(self) -> None:
        for path, seeds, test_one_input in HARNESSES:
            for index, seed in enumerate(seeds):
                with self.subTest(harness=Path(path).name, seed=index):
                    test_one_input(seed)

    def test_seeds_land_in_a_directory(self) -> None:
        """The harness appends this directory when no input file is named."""
        directory = Path(naming.write_seeds(naming.SEEDS))
        self.addCleanup(shutil.rmtree, directory)
        written = sorted(path.read_bytes() for path in directory.iterdir())
        self.assertEqual(written, sorted(naming.SEEDS))


class Discovery(unittest.TestCase):
    """Harnesses are found by the text Scorecard and the central job use."""

    def test_only_harnesses_carry_the_import(self) -> None:
        git = shutil.which("git")
        if git is None or not (ROOT / ".git").exists():
            self.skipTest("needs a git checkout to list tracked files")
        listed = subprocess.run(
            [git, "ls-files", "-z", "--", "*.py"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout.decode()
        needle = "import " + "atheris"
        found = {
            name
            for name in listed.split("\0")
            if name and needle in (ROOT / name).read_text(encoding="utf-8")
        }
        self.assertEqual(
            found,
            {f"tests/{Path(path).name}" for path, _, _ in HARNESSES},
        )


class NamingOracles(unittest.TestCase):
    """Each naming oracle rejects a deliberately wrong result."""

    def test_slugify_oracle(self) -> None:
        naming.check_slugify("Maintenance/3.7.10", "maintenance-3.7.10")
        for value, wrong in (
            ("Maintenance/3.7.10", "maintenance/3.7.10"),
            ("Maintenance/3.7.10", "Maintenance-3.7.10"),
            ("a//b", "a--b"),
            ("-a-", "-a-"),
            ("///", "x"),
            ("a b", NamingError("refused")),
        ):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                naming.check_slugify(value, wrong)

    def test_project_slugify_oracle(self) -> None:
        naming.check_project_slugify("onap-.github", "onap-github")
        for value, wrong in (
            (".github", ".github"),
            ("onap-.github", "onap--github"),
            ("onap/cps", "onapcps"),
            ("", "x"),
            ("cps", NamingError("refused")),
        ):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                naming.check_project_slugify(value, wrong)

    def test_parse_overrides_oracle(self) -> None:
        naming.check_parse_overrides("a=b,c=d", {"a": "b", "c": "d"})
        for raw, wrong in (
            ("a=b,c=d", {"c": "d", "a": "b"}),
            ("a=b,a=c", {"a": "b"}),
            ("a=b\nc=d", {"a": "b"}),
            ("A=.B", {"A": ".B"}),
            ("no-equals", {}),
            ("a=", {}),
            ("a=b", NamingError("refused")),
        ):
            with self.subTest(raw=raw), self.assertRaises(AssertionError):
                naming.check_parse_overrides(raw, wrong)


class UrlOracles(unittest.TestCase):
    """Each URL oracle rejects a deliberately wrong result."""

    def test_umbrella_oracles(self) -> None:
        urls.check_umbrella(ONAP_CHANGE, "onap")
        for url, wrong in ((ONAP_CHANGE, "On.ap"), ("", "onap"), (" ", "-onap")):
            with self.subTest(url=url), self.assertRaises(AssertionError):
                urls.check_umbrella(url, wrong)
        with self.assertRaises(AssertionError):
            urls.check_umbrella_from("", " ", "onap")
        with self.assertRaises(AssertionError):
            urls.check_umbrella_from("", ONAP_CHANGE, "o.nap")

    def test_umbrella_precedence_oracle(self) -> None:
        server_url, change_url, server, change = urls.planted_umbrellas(
            ["", "onap", "opendaylight"], 1
        )
        self.assertEqual(server_url, "https://gerrit.onap.org/r")
        self.assertEqual(
            change_url, "https://git.opendaylight.org/r/c/opendaylight/+/1"
        )
        self.assertEqual((server, change), ("onap", "opendaylight"))
        urls.check_umbrella_precedence(server, change, "onap", "onap", "opendaylight")
        self.assertEqual(urls.planted_umbrellas(["", "a", "a"], 0)[2:], ("a", "ax"))
        for both, server_only, change_only in (
            ("opendaylight", "onap", "opendaylight"),
            (NamingError("refused"), "onap", "opendaylight"),
            ("onap", NamingError("refused"), "opendaylight"),
            ("onap", "onap", "onap"),
            ("onap", "onap", NamingError("refused")),
        ):
            with self.subTest(both=both), self.assertRaises(AssertionError):
                urls.check_umbrella_precedence(
                    server, change, both, server_only, change_only
                )

    def test_server_url_oracle(self) -> None:
        urls.check_server_url(
            "https://g.onap.org/r/", " /cps/ ", "https://g.onap.org/r/cps"
        )
        for gerrit_url, project, wrong in (
            ("https://g.onap.org/r/", "cps", "https://g.onap.org/r//cps"),
            ("https://g.onap.org/r", "a/b", "https://g.onap.org/r/a-b"),
            ("", "cps", "/cps"),
            ("https://g.onap.org/r", " ", "https://g.onap.org/r/"),
        ):
            with self.subTest(project=project), self.assertRaises(AssertionError):
                urls.check_server_url(gerrit_url, project, wrong)

    def test_change_url_oracle(self) -> None:
        urls.check_change_url(ONAP_CHANGE, "cps", "https://gerrit.onap.org/r/cps")
        for project, wrong in (
            ("cps", "https://gerrit.onap.org/cps"),
            ("cps", "https://evil.example.org/r/cps"),
            ("cps", "ftp://gerrit.onap.org/r/cps"),
            ("cps", "https://gerrit.onap.org/r/cpsx"),
            ("cps", "https:///r/cps"),
            (" ", "https://gerrit.onap.org/r/"),
        ):
            with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                urls.check_change_url(ONAP_CHANGE, project, wrong)

    def test_change_url_oracle_ignores_query_and_fragment(self) -> None:
        mirror = ONAP_CHANGE + "?m=ftp://evil.example.org/r/c/cps"
        urls.check_change_url(mirror, "cps", "https://gerrit.onap.org/r/cps")
        urls.check_change_url("\x01HTTPS://H.org/r/c/x#/c/y", "p", "https://H.org/r/p")
        for change_url, wrong in (
            (mirror, "ftp://evil.example.org/r/cps"),
            ("https://h.example.org/r?x=/c/", "https://h.example.org/r/p"),
            ("https://h.example.org/r#/c/", "https://h.example.org/r/p"),
            ("https://h.example.org/r/c/x#/c/", "https://h.example.org/r/c/x/p"),
            ("https:h.example.org/r/c/x", "https://h.example.org/r/p"),
        ):
            with self.subTest(url=change_url), self.assertRaises(AssertionError):
                urls.check_change_url(change_url, "p", wrong)

    def test_change_url_oracle_requires_a_hostname(self) -> None:
        urls.check_change_url(
            "https://u@[::1]:8080/r/c/x", "p", "https://u@[::1]:8080/r/p"
        )
        for change_url, wrong in (
            ("https:///r/c/x", "https:///r/p"),
            ("https://user@/r/c/x", "https://user@/r/p"),
            ("https://:8080/r/c/x", "https://:8080/r/p"),
            ("https://[]/r/c/x", "https://[]/r/p"),
        ):
            with self.subTest(url=change_url), self.assertRaises(AssertionError):
                urls.check_change_url(change_url, "p", wrong)

    def test_repository_url_from_oracle(self) -> None:
        for gerrit_url, change_url, wrong in (
            ("https://g.example.org/r", ONAP_CHANGE, "https://gerrit.onap.org/r/cps"),
            ("", ONAP_CHANGE, "https://gerrit.onap.org/cps"),
            ("", "", "https://gerrit.onap.org/r/cps"),
        ):
            with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                urls.check_repository_url_from(gerrit_url, change_url, "cps", wrong)

    def test_planted_oracle(self) -> None:
        url, project, umbrella, repository = urls.planted(["gerrit", "onap", "cps"], 1)
        self.assertEqual(url, ONAP_CHANGE)
        urls.check_planted(url, project, umbrella, repository, "onap", repository)
        for wrong_umbrella, wrong_repository in (
            ("gerrit", repository),
            ("onap", "https://gerrit.onap.org/cps"),
            ("onap", NamingError("refused")),
        ):
            with (
                self.subTest(umbrella=wrong_umbrella),
                self.assertRaises(AssertionError),
            ):
                urls.check_planted(
                    url, project, umbrella, repository, wrong_umbrella, wrong_repository
                )


class VersionOracles(unittest.TestCase):
    """Each version and retry oracle rejects a deliberately wrong result."""

    def test_version_oracle(self) -> None:
        versions.check_version("0.11.0", None)
        versions.check_version("0.10.1", ReadTheDocsError("old"))
        for version, wrong in (
            ("0.10.1", None),
            ("0.11.0", ReadTheDocsError("old")),
            ("1" * 5000, ReadTheDocsError("old")),
            ("0.10." + "9" * 5000, None),
            ("latest", None),
            ("x1", None),
            ("0.11.0rc1", None),
            ("0.11.1rc1", ReadTheDocsError("old")),
            ("2!0.1", ReadTheDocsError("old")),
            ("  ", ReadTheDocsError("old")),
        ):
            with self.subTest(version=version[:12]), self.assertRaises(AssertionError):
                versions.check_version(version, wrong)

    def test_wait_oracle(self) -> None:
        versions.check_wait(None)
        versions.check_wait(60)
        for wrong in (True, 0, 61, 1.0, "5"):
            with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                versions.check_wait(wrong)

    def test_planted_waits_oracle(self) -> None:
        versions.check_planted_waits("7", "project-details", 1, (8, 2, None))
        for digits, command, attempt, wrong in (
            ("7", "project-details", 1, (7, 2, None)),
            ("9" * 5000, "project-details", 1, (61, 2, None)),
            ("", "project-details", 3, (60, 8, None)),
            ("7", "project-create", 1, (8, 2, None)),
            ("7", "project-details", 1, (8, None, None)),
            ("7", "project-details", 1, (8, 2, 2)),
        ):
            with self.subTest(wrong=wrong[:2]), self.assertRaises(AssertionError):
                versions.check_planted_waits(digits, command, attempt, wrong)


if __name__ == "__main__":
    _ = unittest.main()
