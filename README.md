<!--
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
-->

# 📚 ReadTheDocs Build

<!-- prettier-ignore-start -->
<!-- markdownlint-disable-next-line MD013 -->
[![Linux Foundation](https://img.shields.io/badge/Linux-Foundation-blue)](https://linuxfoundation.org/) [![Source Code](https://img.shields.io/badge/GitHub-100000?logo=github&logoColor=white&color=blue)](https://github.com/lfreleng-actions/rtd-build-action) [![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/lfreleng-actions/rtd-build-action/badge)](https://scorecard.dev/viewer/?uri=github.com/lfreleng-actions/rtd-build-action)
<!-- prettier-ignore-end -->

## rtd-build-action

Verifies or publishes a project's documentation on ReadTheDocs.

The action runs two lanes. **Verify** reports what a merge would do and
changes nothing, which suits a patchset check. **Merge** creates the
project when absent, attaches it to the umbrella project, sets the
landing version, triggers a build and waits for the result.

It drives the ReadTheDocs API through
[`lftools-uv`][lftools-uv], run via `uvx` so that release-engineering
tooling stays out of the interpreter a documentation build uses.

## Usage Example

<!-- markdownlint-disable MD046 -->

```yaml
steps:
  - uses: astral-sh/setup-uv@v6

  - name: "Publish documentation"
    uses: lfreleng-actions/rtd-build-action@main
    with:
      mode: "merge"
      rtd_token: ${{ secrets.RTD_TOKEN }}
      gerrit_project: ${{ inputs.gerrit_project }}
      gerrit_url: ${{ vars.GERRIT_URL }}
      branch: ${{ inputs.gerrit_branch }}
```

<!-- markdownlint-enable MD046 -->

A patchset check needs the mode change alone:

<!-- markdownlint-disable MD046 -->

```yaml
  - name: "Check documentation configuration"
    uses: lfreleng-actions/rtd-build-action@main
    with:
      mode: "verify"
      rtd_token: ${{ secrets.RTD_TOKEN }}
      gerrit_project: ${{ inputs.gerrit_project }}
      gerrit_url: ${{ vars.GERRIT_URL }}
```

<!-- markdownlint-enable MD046 -->

## Name resolution

The action derives the ReadTheDocs slugs so a caller supplies nothing
beyond the Gerrit values it already holds.

The umbrella comes from the Gerrit host. A `gerrit_url` of
`https://gerrit.onap.org/r` yields `onap`, one on `gerrit.o-ran-sc.org`
yields `o-ran-sc`, and one on `git.opendaylight.org` yields
`opendaylight`. Where `gerrit_url` stays empty the action reads the same
host from `gerrit_change_url` instead.

<!-- markdownlint-disable MD013 -->

| Value            | Derivation                                              |
| ---------------- | ------------------------------------------------------- |
| Project          | `<umbrella>-<gerrit project>`; see the slug rules below |
| Umbrella project | `<umbrella>-<parent_suffix>`                            |
| Version          | The branch name, slugified                              |

<!-- markdownlint-enable MD013 -->

Two automatic fallbacks handle an organisation that imported existing
documentation, where the top-level docs sit under the bare umbrella name
rather than a suffixed one:

- When `<umbrella>-doc` is absent but `<umbrella>` exists, the umbrella
  project resolves to `<umbrella>`.
- When the change targets the umbrella's own documentation repository and
  the derived project is absent, it resolves the same way.

Both probe the API rather than carrying a hardcoded list, so no project
needs configuration to benefit.

Set `project` or `parent_project` to bypass derivation, or supply
`project_overrides` as `from=to` pairs for a project following no
derivable rule.

## Project slugs and version slugs differ

ReadTheDocs applies different rules to the two, so the action carries a
slugifier for each.

| Slug    | Admits                | Because                              |
| ------- | --------------------- | ------------------------------------ |
| Version | `[a-z0-9._-]`         | a version carries dots: `3.7.10`     |
| Project | `[a-z0-9_-]`          | the project slug is a Django slug    |

A project slug drops the dot a version slug keeps, and any run of
hyphens left behind collapses:

| Gerrit project        | Project slug               |
| --------------------- | -------------------------- |
| `cps`                 | `onap-cps`                 |
| `cps/ncmp-dmi-plugin` | `onap-cps-ncmp-dmi-plugin` |
| `.github`             | `onap-github`              |

Reusing the version rules for a project name produced `onap-.github`,
which the API rejects with HTTP 400.

## Branch names and version slugs

ReadTheDocs addresses a version by slug: it lowercases the branch name
and replaces every character outside `[a-z0-9._-]` with a hyphen. A
branch named `maintenance/3.7.10` lives at `maintenance-3.7.10`.

Passing a raw branch name produces a request path that does not resolve.
The action slugifies every branch before it reaches the API.

The repository's default branch is a separate case. ReadTheDocs tracks
that branch under its `latest` alias rather than giving it a version slug,
so a request for a version named `master` addresses something that does
not exist. The action maps `master` and `main` onto that alias
automatically; set `default_branch` when a repository uses another name.

The `latest` alias and `default_version` serve separate roles.
ReadTheDocs fixes the alias, which always tracks the default branch,
while `default_version` names whichever version the landing page serves. A
project may point its landing page at a release branch and still build
its default branch as `latest`, so the action keeps the two apart.

## Creating a project

When the merge lane finds no project it creates one, which needs a
repository URL. The action prefers `gerrit_url`, which already addresses
the Gerrit repository root, so the project path appends directly:

```text
https://gerrit.onap.org/r  +  cps  ->  https://gerrit.onap.org/r/cps
```

Given `gerrit_change_url` alone, the action derives the same result
from the review path preceding the `/c/` segment. A change URL
points at a review rather than a repository, so recording it would leave
the new project unable to clone anything:

<!-- markdownlint-disable MD013 -->

| Change URL                                       | Derived repository                         |
| ------------------------------------------------ | ------------------------------------------ |
| `https://gerrit.onap.org/r/c/cps/+/1`            | `https://gerrit.onap.org/r/cps`            |
| `https://git.opendaylight.org/gerrit/c/docs/+/1` | `https://git.opendaylight.org/gerrit/docs` |

<!-- markdownlint-enable MD013 -->

Set `repository_url` to override both. Where neither Gerrit URL arrives
and no override does either, the action stops with an explanation rather
than recording an address that cannot work.

## Inputs

<!-- markdownlint-disable MD013 -->

| Input               | Required | Default   | Description                                                  |
| ------------------- | -------- | --------- | ------------------------------------------------------------ |
| `mode`              | True     |           | Lane to run: `verify` or `merge`                             |
| `rtd_token`         | True     |           | ReadTheDocs API token                                        |
| `gerrit_project`    | False    |           | Gerrit project path, e.g. `cps` or `cps/ncmp-dmi-plugin`     |
| `gerrit_url`        | False    |           | Gerrit server URL; preferred source for both derivations     |
| `gerrit_change_url` | False    |           | Gerrit change URL; used when `gerrit_url` stays empty        |
| `branch`            | False    |           | Branch under change                                          |
| `default_branch`    | False    |           | Branch published as the default version; empty accepts both  |
| `project`           | False    |           | ReadTheDocs project slug; empty derives one                  |
| `parent_project`    | False    |           | Umbrella project slug; empty derives one                     |
| `parent_suffix`     | False    | `doc`     | Suffix appended to the umbrella name for its docs project    |
| `project_overrides` | False    |           | Newline or comma separated `from=to` slug rewrites           |
| `default_version`   | False    | `latest`  | Version ReadTheDocs serves as the landing page               |
| `repository_url`    | False    |           | Repository URL recorded when creating a project              |
| `homepage`          | False    |           | Homepage URL recorded when creating a project                |
| `build_timeout`     | False    | `1800`    | Seconds to wait for a documentation build                    |
| `create_timeout`    | False    | `600`     | Seconds to wait for a new project to appear                  |
| `poll_interval`     | False    | `10`      | Seconds between polls while waiting                          |
| `lftools_version`   | False    | `0.11.0`  | Version of `lftools-uv` to run; 0.11.0 or later              |
| `summary`           | False    | `true`    | Write a report to the workflow step summary                  |

<!-- markdownlint-enable MD013 -->

## Outputs

<!-- markdownlint-disable MD013 -->

| Output               | Description                                            |
| -------------------- | ------------------------------------------------------ |
| `project`            | ReadTheDocs project slug the action used               |
| `parent_project`     | Umbrella project slug the action used                  |
| `version_slug`       | Version slug the action built                          |
| `project_exists`     | Whether the project exists on ReadTheDocs              |
| `project_created`    | Whether this run created the project                   |
| `subproject_created` | Whether this run attached the project to its umbrella  |
| `version_activated`  | Whether this run made a discovered version visible     |
| `build_id`           | Build that published the documentation, when one ran   |
| `build_success`      | Whether the documentation build succeeded              |
| `cancelled_builds`   | Builds Read the Docs cancelled during this run         |
| `documentation_url`  | URL of the published documentation                     |
| `outcome_json`       | Complete outcome as a JSON string                      |

<!-- markdownlint-enable MD013 -->

## Requirements

The action needs `uvx` on `PATH`. Add
[`astral-sh/setup-uv`](https://github.com/astral-sh/setup-uv) before it.

The action provides its own Python 3.13 through
[`actions/setup-python`](https://github.com/actions/setup-python) and
runs its helpers on that interpreter in isolated mode (`-I`), so the
`python3` on the caller's `PATH` and any modules in the workspace play
no part. It leaves the caller's `PATH` and environment unchanged.

Pin `lftools_version` to keep runs reproducible. The default is 0.11.0,
and the action refuses an older release before it calls Read the Docs.
Version 0.11.0 is the first with the `pinned` extra, which the action
requests: it fixes every dependency at the version the release's lock
file records, so a new release of a dependency cannot break a build.
Since 0.9.0, lftools-uv exits 3 when a project or version is missing,
which is how the action tells "not there yet" from any other failure.
An empty `lftools_version` runs the newest release.

## Merge lane sequence

```text
resolve names
  -> create project when absent, wait until visible
  -> attach to umbrella when the two differ
  -> set the landing version when it differs
  -> build the branch
       (build the default version first when the branch is unknown)
  -> activate a newly discovered version
```

A failed build fails the action and names the Read the Docs build page,
where the build log explains why. Every step reports through the step
summary and the `outcome_json` output.

## Superseded builds

Read the Docs keeps one build queue per version. Triggering a build
cancels any queued or running build of the same version, so a build
the action triggered can end cancelled through no fault of the change:
a second merge landed moments later, or the repository's own webhook
built the same merge.

A cancellation says nothing about the documentation, so the action does
not report it as a failure:

<!-- markdownlint-disable MD013 -->

| On cancellation                                  | The action                                  |
| ------------------------------------------------ | ------------------------------------------- |
| A newer build of the same version is running     | Follows that build and reports its result   |
| No newer build is running                        | Triggers another build                      |
| No newer build is running after three triggers   | Fails, saying so                            |
| A newer build is running after ten follows       | Fails, naming the follow count and build    |

<!-- markdownlint-enable MD013 -->

Each limit counts its own kind of build. The action triggers at most
three builds, since each trigger loads the API. Following a newer
build polls it and nothing more, and a burst of merges can supersede
build after build, each containing the change, so follows have a
separate and larger limit of ten. Neither counts against the other, and
the build timeout bounds the whole wait. The follow limit applies when
there is a newer build to follow: when a followed build ends cancelled
with nothing newer running, the action triggers again within its
trigger limit.

The `cancelled_builds` output counts every cancellation the action
observed, whether it then followed a newer build or triggered again,
and the step summary shows it when non-zero.

A newer build checks out the branch after the merge under test, so its
result covers that change too; `build_id` then names the build that
published. The action never follows a build of another version, nor an
older build, which cannot contain the merge.

## Transient API failures

The API throttles bursts of requests with HTTP 429, which a wave of
merges across ONAP projects readily triggers, and now and then answers
with a server error. Neither says anything about the documentation, so
the action repeats the request:

- **HTTP 429**: any request repeats after the wait Read the Docs names,
  plus one second and capped at 60 seconds, until its waits would
  exceed 300 seconds in all. A burst of merges throttles for far longer
  than five short waits add up to. Even a build trigger can
  repeat, because a throttled request never reached the handler.
- **HTTP 5xx**: a request repeats, up to five attempts in all, when
  running it twice leaves the same result: reads, and updates that set
  a fixed value. Creating a project or subproject, or triggering a
  build, may already have taken effect, and the action reports the
  error instead.

Any other failure stops the action at once. Nor does a build trigger
retry past the build timeout: a build started after the action stops
watching would publish unmonitored.

Once the action has triggered a build, the build runs on Read the Docs
whatever happens to the next status check. A status check that still
fails transiently after its retries never fails the run: the action
logs a warning and keeps polling until the build timeout. A timeout
reached while status checks were still failing says so and quotes the
last error, which tells a throttled API apart from a slow build. After
a cancellation, a search for a newer build that fails transiently
repeats at the poll interval too, rather than triggering a redundant
build that would cancel the newer one.

## Testing

The suite runs against a fake client and a stubbed command line, so it
needs no credentials and no network access:

```bash
python3 -m unittest discover -s tests -p "test_*.py"
```

Coverage spans slug conversion, umbrella derivation for three
organisations, both fallbacks, the verify lane leaving the API untouched,
project and subproject creation, landing-version handling, branch
discovery, version activation, a failing build, the handling of
superseded builds, the retrying of transient API failures and polling
through them once a build has started.

### Fuzzing

Three [Atheris](https://github.com/google/atheris) harnesses check the
code that parses caller input: `tests/fuzz_rtd_naming.py` (slugs and
project overrides), `tests/fuzz_gerrit_urls.py` (umbrella and repository
URL derivation) and `tests/fuzz_version_checks.py` (the `lftools_version`
gate and the throttle hint). The organisation's daily fuzz job runs
them; `tests/test_fuzz_harnesses.py` replays their seeds in the suite
above. To fuzz one by hand from the repository root:

```bash
pip install atheris
python3 tests/fuzz_rtd_naming.py -max_total_time=60
```

Name input files instead to replay them once.

[lftools-uv]: https://github.com/lfreleng-actions/lftools-uv
