# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz the lftools-uv version gate and the retry hint reader.

Contracts checked, in the modules' own words:

- ``lib.lftools_version.require_supported_version``: "Refuse an
  lftools-uv version older than MINIMUM_VERSION. An empty version runs
  the newest release, which qualifies. The release numbers are
  compared, not the strings"; "A pre-release or development release of
  0.11.0 ... is refused too. A leading ``v`` ... change[s] nothing; a
  later epoch sorts after every release without one, so it qualifies.
  Surrounding whitespace is ignored". It returns or raises
  ReadTheDocsError, which lib.cli.main reports; nothing else escapes.
- ``lib.rtd_client.retry_wait``: "Return the seconds to wait before
  repeating a failed command. None means the failure is not transient,
  or the command cannot safely repeat after it." A throttled command
  waits "One second beyond the hint", capped at MAX_WAIT ("a cap keeps
  an outsized hint from stalling the job"); a server error repeats only
  the commands that "leave the same result however often they run".

The expected verdicts compare release numbers by length and digits
rather than through int, so they hold for numbers of any size.

Input layout: the first byte is the retry attempt (0 to 255). The rest
decodes as UTF-8 with ``surrogateescape``, so invalid bytes arrive as
lone surrogates, and splits on the first two NUL characters into the
version, the command and the error detail.

Run ``python tests/fuzz_version_checks.py`` from the repository root to
fuzz from the seeds below, or name input files to replay them once.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.lftools_version import require_supported_version  # noqa: E402
from lib.rtd_client import (  # noqa: E402 - path set above
    MAX_WAIT,
    ReadTheDocsError,
    retry_wait,
)

#: The oldest supported release, as the gate's docstring names it.
MINIMUM = ("0", "11", "0")

#: The commands the client documents as safe to repeat: reads, and
#: updates that set a fixed value.
REPEATABLE = (
    "project-details",
    "project-update",
    "project-version-details",
    "project-version-update",
    "project-build-details",
    "project-build-list",
    "subproject-list",
)

_PLAIN = re.compile(r"[vV]?([0-9]+(?:\.[0-9]+)*)", re.ASCII)
_EPOCH = re.compile(r"[vV]?([0-9]+)![0-9]+(?:\.[0-9]+)*", re.ASCII)
_EARLY = re.compile(
    r"[vV]?(?:0+!)?([0-9]+(?:\.[0-9]+)*)[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview|dev)[0-9]*",
    re.ASCII | re.IGNORECASE,
)
_ASCII_DIGITS = frozenset("0123456789")

SEEDS: tuple[bytes, ...] = (
    b"\x01\x00project-details\x00HTTP 429: Expected available in 7 seconds.",
    b"\x02",
    b"\x0011.0\x00project-build-trigger\x00HTTP 429: Request was throttled.",
    b"\x03v0.10.1\x00project-version-update\x00HTTP 503: Service Unavailable",
    b"\x04 0.12.3 \x00project-create\x00HTTP 500: Server error",
    b"\x050!0.10.1\x00project-details\x00HTTP 404: Not found",
    b"\x061!0.1.0\x00subproject-list\x00HTTP 502",
    b"\x070.11.0rc1\x00x\x00HTTP 4290 HTTP 429",
    b"\x080.11.0.dev1\x00\x00HTTP 429 Expected available in 0 second",
    b"\x09latest\x00project-details\x00HTTP 429 Expected available in 59 seconds",
    b"\x0a0.100.0\x00project-details\x00HTTP 429 Expected available in 60 seconds",
    (
        "\x0b\u0661.\u0661\u0661\x00project-details\x00"
        + "HTTP 429 Expected available in \u0663 seconds"
    ).encode(),
    b"\x0c\xff\xfe0.11\x00\xed\xa0\x80\x00HTTP 429 \xff",
    b"\xff0.9.0\x00project-build-list\x00HTTP 500",
    b"\x01" + b"1" * 5000 + b"\x00project-details\x00HTTP 429",
    b"\x01" + b"1" * 5000 + b"!0.1\x00x\x00",
    b"\x010.10." + b"9" * 5000 + b"\x00x\x00",
    b"\x01\x00project-details\x00HTTP 429: Expected available in "
    + b"1" * 5000
    + b" seconds.",
    b"\x01\x00project-details\x00" + b"0" * 5000 + b"7",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _number_key(digits: str) -> tuple[int, str]:
    """Order ASCII digit strings by value without converting them."""
    significant = digits.lstrip("0")
    return len(significant), significant


def _release_key(release: str) -> list[tuple[int, str]]:
    parts = release.split(".")
    parts += ["0"] * (len(MINIMUM) - len(parts))
    return [_number_key(part) for part in parts]


def _minimum_key(width: int) -> list[tuple[int, str]]:
    parts = list(MINIMUM) + ["0"] * (width - len(MINIMUM))
    return [_number_key(part) for part in parts]


def expected_version_verdict(version: str) -> bool | None:
    """True for accepted, False for refused, None where not modelled."""
    value = version.strip()
    if not value:
        return True
    start = value[1:] if value[:1] in ("v", "V") else value
    if not start[:1].isdecimal():
        return False
    plain = _PLAIN.fullmatch(value)
    if plain:
        release = _release_key(plain.group(1))
        return release >= _minimum_key(len(release))
    epoch = _EPOCH.fullmatch(value)
    if epoch and epoch.group(1).strip("0"):
        return True
    early = _EARLY.fullmatch(value)
    if early:
        release = _release_key(early.group(1))
        minimum = _minimum_key(len(release))
        if release == minimum:
            return False
        return release > minimum
    return None


def check_version(version: str, outcome: ReadTheDocsError | None) -> None:
    """Hold the version gate to its documented verdicts."""
    expected = expected_version_verdict(version)
    if expected is True:
        _require(outcome is None, f"{version!r} refused: {outcome!r}")
    elif expected is False:
        _require(isinstance(outcome, ReadTheDocsError), f"{version!r} must be refused")


def check_wait(outcome: object) -> None:
    """A wait is None or a whole number of seconds from 1 to MAX_WAIT."""
    if outcome is None:
        return
    _require(type(outcome) is int, f"wait {outcome!r} is not an int")
    _require(
        isinstance(outcome, int) and 1 <= outcome <= MAX_WAIT,
        f"wait {outcome!r} is outside 1 to {MAX_WAIT}",
    )


def expected_throttle_wait(digits: str, attempt: int) -> int:
    """One second beyond a named hint, or a doubling wait, capped."""
    if not digits:
        return min(1 << attempt, MAX_WAIT)
    significant = _number_key(digits)
    if significant >= _number_key(str(MAX_WAIT)):
        return MAX_WAIT
    # Leading zeroes would count against int's digit limit.
    return int(significant[1] or "0") + 1


def check_planted_waits(
    digits: str, command: str, attempt: int, outcomes: tuple[object, object, object]
) -> None:
    """Throttled, server-error and client-error details planted from input."""
    throttled, server_error, client_error = outcomes
    want = expected_throttle_wait(digits, attempt)
    _require(throttled == want, f"throttled wait {throttled!r}, want {want!r}")
    want_server = min(1 << attempt, MAX_WAIT) if command in REPEATABLE else None
    _require(
        server_error == want_server,
        f"server error wait {server_error!r} for {command!r}, want {want_server!r}",
    )
    _require(client_error is None, f"client error wait {client_error!r}")


def throttled_detail(digits: str) -> str:
    """A throttling message naming the given wait, or none when empty."""
    hint = f" Expected available in {digits} seconds." if digits else ""
    return "Error: Build '35' failed with HTTP 429: Request was throttled." + hint


def test_one_input(data: bytes) -> None:
    """Run one input through the version gate and the retry hint."""
    attempt = data[0] if data else 0
    fields = data[1:].decode("utf-8", "surrogateescape").split("\x00", 2)
    fields += [""] * (3 - len(fields))
    version, command, detail = fields

    outcome: ReadTheDocsError | None = None
    try:
        require_supported_version(version)
    except ReadTheDocsError as exc:
        outcome = exc
    check_version(version, outcome)

    check_wait(retry_wait(command, detail, attempt))

    digits = "".join(c for c in detail if c in _ASCII_DIGITS)
    outcomes = (
        retry_wait(command, throttled_detail(digits), attempt),
        retry_wait(command, "Error: failed with HTTP 503: Unavailable", attempt),
        retry_wait(command, "Error: failed with HTTP 404: Not found", attempt),
    )
    for wait in outcomes:
        check_wait(wait)
    check_planted_waits(digits, command, attempt, outcomes)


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
