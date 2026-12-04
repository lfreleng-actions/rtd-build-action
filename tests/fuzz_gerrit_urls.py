# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz the Gerrit URL derivation in lib.rtd_naming.

Contracts checked, in the module's own words:

- ``umbrella_from_url``: "Linux Foundation Gerrit hosts follow
  ``<service>.<umbrella>.org``, so a host of ``gerrit.onap.org`` yields
  ``onap``"; "The umbrella feeds project slugs, so it follows the
  project rules"; raises NamingError "If the URL carries no
  recognisable umbrella."
- ``umbrella_from``: "Prefers the server URL ... Falls back to a change
  URL"; raises NamingError "If neither value yields an umbrella."
- ``repository_url_from_server``: "the project path appends directly";
  raises NamingError "If either value is empty."
- ``repository_url_from_change``: "Taking everything before ``/c/``
  keeps both correct"; raises NamingError "If the URL carries no
  recognisable review path."
- ``repository_url_from``: "Prefers the Gerrit server URL"; raises
  NamingError "If neither value yields a repository URL."

Only NamingError may escape: lib.cli.main catches it and nothing wider.

Input layout: the bytes decode as UTF-8 with ``surrogateescape``, so
invalid bytes arrive as lone surrogates, then split on the first two
NUL characters into the Gerrit URL, the change URL and the Gerrit
project. The same fields also seed a planted change URL whose umbrella
and repository URL are known by construction, and a planted server and
change URL pair whose distinct umbrellas show which source wins.

Run ``python tests/fuzz_gerrit_urls.py`` from the repository root to
fuzz from the seeds below, or name input files to replay them once.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.rtd_naming import (  # noqa: E402 - path set above
    NamingError,
    repository_url_from,
    repository_url_from_change,
    repository_url_from_server,
    umbrella_from,
    umbrella_from_url,
)

#: A project slug: allowed characters, no hyphen at either end, no run.
_PROJECT_SHAPE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", re.ASCII)

#: A URL scheme as urlsplit accepts it, before it lowercases it.
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*", re.ASCII | re.IGNORECASE)

#: What urlsplit strips from the front of a URL: C0 controls and space.
_C0_OR_SPACE = "".join(chr(code) for code in range(0x21))

_LABEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")

#: Review path prefixes the planted URL rotates through; none is "/c".
_PREFIXES = ("", "/r", "/gerrit", "/r/sub")

SEEDS: tuple[bytes, ...] = (
    b"https://gerrit.onap.org/r\x00https://gerrit.onap.org/r/c/cps/+/1\x00cps",
    b"\x00https://gerrit.onap.org/r/c/cps/+/1\x00cps/ncmp-dmi-plugin",
    b"\x00https://git.opendaylight.org/gerrit/c/docs/+/1\x00docs",
    b"https://gerrit.o-ran-sc.org/r/\x00\x00/doc/",
    b"gerrit.onap.org\x00\x00cps",
    b"localhost\x00https://gerrit.onap.org/\x00cps",
    b"\x00\x00",
    b"  \x00  \x00  ",
    b"http://[gerrit.onap.org\x00https://[x/c/1\x00p",
    b"\x00https://[x]/r/c/cps/+/1\x00cps",
    "https://gerrit.onap\uff03.org/r\x00\x00cps".encode(),
    b"\x00HTTPS://Gerrit.ONAP.org//r//c//cps\x00 /cps/ ",
    b"\x00https://gerrit.onap.org/r/c/c/c/x\x00a\tb",
    b"\x00https://h.example.org/r?x=/c/\x00p",
    b"\x00https://h.example.org/r#/c/\x00p",
    b"\x00https://gerrit.onap.org/r/c/cps/+/1?m=ftp://evil.example.org/r/c/cps\x00cps",
    b"\x00\x01HTTPS://gerrit.onap.org/r/c/cps#x/c/y\x00cps",
    b"\x00https:///r/c/x\x00p",
    b"\x00https://user@:8080/r/c/x\x00p",
    b"http://\xff\xfe.example.org\x00\x00\xed\xa0\x80",
    b"\x00https://gerrit.onap.org/" + b"r/" * 1024 + b"c/x\x00cps",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _stripped_project(project: str) -> str:
    return project.strip().strip("/")


def check_umbrella(url: str, outcome: str | NamingError) -> None:
    """An umbrella is a project slug; an empty URL is refused."""
    if not url.strip():
        _require(isinstance(outcome, NamingError), f"{url!r} must be refused")
        return
    if isinstance(outcome, str):
        _require(
            _PROJECT_SHAPE.fullmatch(outcome) is not None,
            f"{url!r} -> {outcome!r}, not a project slug",
        )


def check_umbrella_from(
    gerrit_url: str, change_url: str, outcome: str | NamingError
) -> None:
    """Refuse two empty sources; otherwise hold to the umbrella rules."""
    if not gerrit_url.strip() and not change_url.strip():
        _require(isinstance(outcome, NamingError), "two empty sources must fail")
        return
    check_umbrella(gerrit_url if gerrit_url.strip() else change_url, outcome)


def expected_server_url(gerrit_url: str, project: str) -> str | None:
    """Join the server URL and project; None means refused."""
    if not gerrit_url.strip() or not project.strip():
        return None
    return f"{gerrit_url.strip().rstrip('/')}/{_stripped_project(project)}"


def check_server_url(gerrit_url: str, project: str, outcome: str | NamingError) -> None:
    """Hold repository_url_from_server to a direct append."""
    expected = expected_server_url(gerrit_url, project)
    if expected is None:
        _require(isinstance(outcome, NamingError), "an empty value must fail")
        return
    _require(outcome == expected, f"got {outcome!r}, want {expected!r}")


def _hostname(netloc: str) -> str:
    """Take the host from a netloc the way urlparse's hostname does.

    Drop any userinfo up to the last ``@``, then take the text inside
    brackets when there are any, else the text before the first ``:``.
    """
    hostinfo = netloc.rpartition("@")[2]
    _, bracket, bracketed = hostinfo.partition("[")
    if bracket:
        return bracketed.partition("]")[0]
    return hostinfo.partition(":")[0]


def expected_change_url(change_url: str, project: str) -> str | None:
    """Split the change URL by hand; None means it must be refused.

    Follows the steps urlsplit takes: strip leading C0 controls and
    space, drop tabs and newlines, take a scheme before the first colon,
    then a netloc after ``//`` up to the first ``/``, ``?`` or ``#``, and
    a path up to the first ``?`` or ``#``. Query and fragment text never
    supplies the origin or the ``/c/`` review segment, and a netloc with
    no hostname yields no repository URL.
    """
    text = change_url.strip().lstrip(_C0_OR_SPACE)
    text = re.sub(r"[\t\r\n]", "", text)
    scheme, colon, rest = text.partition(":")
    if not colon or _SCHEME.fullmatch(scheme) is None or rest[:2] != "//":
        return None
    rest = rest[2:]
    cut = next((i for i, c in enumerate(rest) if c in "/?#"), len(rest))
    netloc = rest[:cut]
    if not _hostname(netloc):
        return None
    path = re.split(r"[?#]", rest[cut:], maxsplit=1)[0]
    marker = "/c/"
    if marker not in path:
        return None
    base = path[: path.index(marker)].rstrip("/")
    return f"{scheme.lower()}://{netloc}{base}/{_stripped_project(project)}"


def check_change_url(change_url: str, project: str, outcome: str | NamingError) -> None:
    """A repository URL is exactly the change URL's origin and prefix.

    A URL with no scheme, no hostname in its ``//`` netloc or no ``/c/``
    in its path must be refused. One that splits may still be refused
    when urlparse rejects its netloc; the planted URLs check that a
    well-formed one is not.
    """
    if not project.strip():
        _require(isinstance(outcome, NamingError), "an empty project must fail")
        return
    expected = expected_change_url(change_url, project)
    if expected is None:
        _require(isinstance(outcome, NamingError), f"{change_url!r} must be refused")
        return
    if isinstance(outcome, str):
        _require(outcome == expected, f"got {outcome!r}, want {expected!r}")


def check_repository_url_from(
    gerrit_url: str, change_url: str, project: str, outcome: str | NamingError
) -> None:
    """Prefer the server URL, fall back to the change URL, else refuse."""
    if gerrit_url.strip():
        check_server_url(gerrit_url, project, outcome)
    elif change_url.strip():
        check_change_url(change_url, project, outcome)
    else:
        _require(isinstance(outcome, NamingError), "two empty sources must fail")


def planted(fields: list[str], size: int) -> tuple[str, str, str, str]:
    """Build a change URL whose umbrella and repository URL are known.

    Returns the change URL, the project, the umbrella it must yield and
    the repository URL it must yield.
    """
    service = "".join(c for c in fields[0] if c in _LABEL_CHARS)[:63] or "gerrit"
    umbrella = "".join(c for c in fields[1] if c in _LABEL_CHARS)[:63] or "onap"
    prefix = _PREFIXES[size % len(_PREFIXES)]
    project = fields[2]
    host = f"{service}.{umbrella}.org"
    change_url = f"https://{host}{prefix}/c/{project}/+/1"
    repository = f"https://{host}{prefix}/{_stripped_project(project)}"
    return change_url, project, umbrella, repository


def check_planted(
    change_url: str,
    project: str,
    umbrella: str,
    repository: str,
    umbrella_outcome: str | NamingError,
    repository_outcome: str | NamingError,
) -> None:
    """A well-formed change URL yields exactly the planted values."""
    _require(
        umbrella_outcome == umbrella,
        f"{change_url!r} -> {umbrella_outcome!r}, want {umbrella!r}",
    )
    if not project.strip():
        _require(
            isinstance(repository_outcome, NamingError), "an empty project must fail"
        )
        return
    _require(
        repository_outcome == repository,
        f"{change_url!r} -> {repository_outcome!r}, want {repository!r}",
    )


def planted_umbrellas(fields: list[str], size: int) -> tuple[str, str, str, str]:
    """Build a server URL and a change URL with distinct known umbrellas.

    Returns the server URL, the change URL and the umbrella each must
    yield.
    """
    server = "".join(c for c in fields[1] if c in _LABEL_CHARS)[:62] or "onap"
    change = "".join(c for c in fields[2] if c in _LABEL_CHARS)[:62] or "odl"
    if change == server:
        change += "x"
    prefix = _PREFIXES[size % len(_PREFIXES)]
    server_url = f"https://gerrit.{server}.org{prefix}"
    change_url = f"https://git.{change}.org{prefix}/c/{fields[2]}/+/1"
    return server_url, change_url, server, change


def check_umbrella_precedence(
    server_umbrella: str,
    change_umbrella: str,
    both: str | NamingError,
    server_only: str | NamingError,
    change_only: str | NamingError,
) -> None:
    """umbrella_from takes the server's umbrella, else the change URL's."""
    _require(both == server_umbrella, f"both -> {both!r}, want {server_umbrella!r}")
    _require(
        server_only == server_umbrella,
        f"server only -> {server_only!r}, want {server_umbrella!r}",
    )
    _require(
        change_only == change_umbrella,
        f"change only -> {change_only!r}, want {change_umbrella!r}",
    )


def _umbrella_from(gerrit_url: str, change_url: str) -> str | NamingError:
    try:
        return umbrella_from(gerrit_url, change_url)
    except NamingError as exc:
        return exc


def _umbrella(url: str) -> str | NamingError:
    try:
        return umbrella_from_url(url)
    except NamingError as exc:
        return exc


def _change(change_url: str, project: str) -> str | NamingError:
    try:
        return repository_url_from_change(change_url, project)
    except NamingError as exc:
        return exc


def test_one_input(data: bytes) -> None:
    """Run one input through every URL check."""
    fields = data.decode("utf-8", "surrogateescape").split("\x00", 2)
    fields += [""] * (3 - len(fields))
    gerrit_url, change_url, project = fields

    for url in (gerrit_url, change_url):
        check_umbrella(url, _umbrella(url))

    check_umbrella_from(gerrit_url, change_url, _umbrella_from(gerrit_url, change_url))

    try:
        server: str | NamingError = repository_url_from_server(gerrit_url, project)
    except NamingError as exc:
        server = exc
    check_server_url(gerrit_url, project, server)

    check_change_url(change_url, project, _change(change_url, project))

    try:
        either: str | NamingError = repository_url_from(gerrit_url, change_url, project)
    except NamingError as exc:
        either = exc
    check_repository_url_from(gerrit_url, change_url, project, either)

    url, planted_project, want_umbrella, want_repository = planted(fields, len(data))
    check_planted(
        url,
        planted_project,
        want_umbrella,
        want_repository,
        _umbrella(url),
        _change(url, planted_project),
    )

    server_url, change_url, server_umbrella, change_umbrella = planted_umbrellas(
        fields, len(data)
    )
    check_umbrella_precedence(
        server_umbrella,
        change_umbrella,
        _umbrella_from(server_url, change_url),
        _umbrella_from(server_url, ""),
        _umbrella_from(" ", change_url),
    )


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
