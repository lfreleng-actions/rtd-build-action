# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz the slug and override helpers in lib.rtd_naming.

Contracts checked, in the module's own words:

- ``slugify``: "Read the Docs lowercases the value and replaces every
  character outside ``[a-z0-9._-]`` with a hyphen", and the result is
  trimmed of hyphens. An empty value, or one that leaves no slug, raises
  NamingError.
- ``project_slugify``: a project slug "admits letters, digits,
  underscores and hyphens. It admits no dot", and "Replacing a separator
  can leave a run of hyphens ... so collapse those and trim the ends."
- ``parse_overrides``: "Parse newline or comma separated ``from=to``
  rewrites"; each side becomes a project slug, an entry without ``=``
  or with an empty side raises NamingError, and a later entry for the
  same source wins.

Only NamingError may escape. The expected results are derived again
from the raw input by the character loops below, not by the module's
regular expressions.

Input layout: the bytes decode as UTF-8 with ``surrogateescape``, so
invalid bytes arrive as lone surrogates, and the whole text feeds every
target.

Run ``python tests/fuzz_rtd_naming.py`` from the repository root to fuzz
from the seeds below, or name input files to replay them once.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.rtd_naming import (  # noqa: E402 - path set above
    NamingError,
    parse_overrides,
    project_slugify,
    slugify,
)

VERSION_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")
PROJECT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-")

#: A project slug: allowed characters, no hyphen at either end, no run.
_PROJECT_SHAPE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", re.ASCII)

SEEDS: tuple[bytes, ...] = (
    b"maintenance/3.7.10",
    b"master",
    b".github",
    b"onap-.github",
    b"--Release--1.0--",
    b"a//b..c__d",
    b"   ",
    b"",
    b"///",
    "\u0130stanbul".encode(),
    "\u212aelvin".encode(),
    "\u03a3\u0391\u03a3".encode(),
    b"bad\xff\xfebytes",
    b"onap/.github=onap-github,cps=cps-docs\nfoo = bar",
    b"a=b,a=c",
    b"a=b,,\n,c=d",
    b"no-equals",
    b"a=,=b",
    b"x==y",
    b"./=.",
    b"Release/" * 512,
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def expected_version_slug(value: str) -> str | None:
    """Derive the version slug from the raw value; None means refused."""
    out: list[str] = []
    in_run = False
    for char in value.strip().lower():
        if char in VERSION_CHARS:
            out.append(char)
            in_run = False
        elif not in_run:
            out.append("-")
            in_run = True
    return "".join(out).strip("-") or None


def expected_project_slug(value: str) -> str | None:
    """Derive the project slug from the raw value; None means refused."""
    out: list[str] = []
    for char in value.strip().lower():
        kept = char if char in PROJECT_CHARS else "-"
        if kept == "-" and out and out[-1] == "-":
            continue
        out.append(kept)
    return "".join(out).strip("-") or None


def expected_overrides(raw: str) -> dict[str, str] | None:
    """Derive the override mapping from the raw text; None means refused."""
    entries: list[str] = []
    current: list[str] = []
    for char in raw:
        if char in "\n,":
            entries.append("".join(current))
            current = []
        else:
            current.append(char)
    entries.append("".join(current))

    overrides: dict[str, str] = {}
    for entry in entries:
        item = entry.strip()
        if not item:
            continue
        source, equals, target = item.partition("=")
        if not equals or not source.strip() or not target.strip():
            return None
        source_slug = expected_project_slug(source)
        target_slug = expected_project_slug(target)
        if source_slug is None or target_slug is None:
            return None
        overrides[source_slug] = target_slug
    return overrides


def check_slugify(value: str, outcome: str | NamingError) -> None:
    """Hold a slugify outcome to the version slug contract."""
    expected = expected_version_slug(value)
    if expected is None:
        _require(isinstance(outcome, NamingError), f"{value!r} must be refused")
        return
    _require(isinstance(outcome, str), f"{value!r} refused: {outcome!r}")
    _require(outcome == expected, f"{value!r} -> {outcome!r}, want {expected!r}")
    _require(set(str(outcome)) <= VERSION_CHARS, f"{outcome!r} leaves the alphabet")
    _require(
        not str(outcome).startswith("-") and not str(outcome).endswith("-"),
        f"{outcome!r} keeps an edge hyphen",
    )


def check_project_slugify(value: str, outcome: str | NamingError) -> None:
    """Hold a project_slugify outcome to the project slug contract."""
    expected = expected_project_slug(value)
    if expected is None:
        _require(isinstance(outcome, NamingError), f"{value!r} must be refused")
        return
    _require(isinstance(outcome, str), f"{value!r} refused: {outcome!r}")
    _require(outcome == expected, f"{value!r} -> {outcome!r}, want {expected!r}")
    _require(
        _PROJECT_SHAPE.fullmatch(str(outcome)) is not None,
        f"{outcome!r} is not a project slug",
    )


def check_parse_overrides(raw: str, outcome: dict[str, str] | NamingError) -> None:
    """Hold a parse_overrides outcome to its documented rewrites."""
    expected = expected_overrides(raw)
    if expected is None:
        _require(isinstance(outcome, NamingError), f"{raw!r} must be refused")
        return
    _require(isinstance(outcome, dict), f"{raw!r} refused: {outcome!r}")
    pairs = list(outcome.items()) if isinstance(outcome, dict) else []
    _require(
        pairs == list(expected.items()),
        f"{raw!r} -> {pairs!r}, want {list(expected.items())!r}",
    )
    for name in (part for pair in pairs for part in pair):
        _require(
            _PROJECT_SHAPE.fullmatch(name) is not None,
            f"{name!r} is not a project slug",
        )


def test_one_input(data: bytes) -> None:
    """Run one input through every naming check."""
    text = data.decode("utf-8", "surrogateescape")

    try:
        version: str | NamingError = slugify(text)
    except NamingError as exc:
        version = exc
    check_slugify(text, version)
    if isinstance(version, str):
        _require(slugify(version) == version, f"slugify not idempotent on {text!r}")

    try:
        project: str | NamingError = project_slugify(text)
    except NamingError as exc:
        project = exc
    check_project_slugify(text, project)
    if isinstance(project, str):
        _require(
            project_slugify(project) == project,
            f"project_slugify not idempotent on {text!r}",
        )

    try:
        overrides: dict[str, str] | NamingError = parse_overrides(text)
    except NamingError as exc:
        overrides = exc
    check_parse_overrides(text, overrides)
    if isinstance(overrides, dict):
        for name in (part for pair in overrides.items() for part in pair):
            _require(project_slugify(name) == name, f"{name!r} is not a fixed point")


def write_seeds(seeds: tuple[bytes, ...]) -> str:
    """Write the seeds to a fresh temporary directory and return its path."""
    directory = Path(tempfile.mkdtemp(prefix="fuzz-seeds-"))
    for index, seed in enumerate(seeds):
        _ = (directory / f"seed-{index:03d}").write_bytes(seed)
    return str(directory)


def main(argv: list[str] | None = None) -> None:
    """Fuzz, or replay named inputs, as the harness contract describes."""
    import atheris  # type: ignore[import-untyped,import-not-found]  # pyright: ignore[reportMissingModuleSource]

    args = list(sys.argv if argv is None else argv)
    if not any(Path(arg).is_file() for arg in args[1:]):
        args.append(write_seeds(SEEDS))
    # instrument_all exists at runtime but is missing from the stubs.
    atheris.instrument_all()  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    _ = atheris.Setup(args, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
