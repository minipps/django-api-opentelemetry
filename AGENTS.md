# Working on django-api-opentelemetry

For people and coding agents alike. User documentation is in `docs/`.

## Layout

| File in `src/django_api_opentelemetry/` | What it does |
| --- | --- |
| `apps.py` | Adds the middleware, connects the error signal, installs the framework hooks |
| `_config.py` | Reads and validates the `DJANGO_API_OTEL` setting |
| `middleware.py` | Follows each request from start to finish, including streaming |
| `_telemetry.py` | Creates the spans, metrics and log events |
| `_ninja.py`, `_drf.py` | Wrap the framework methods that every request goes through |
| `_export.py` | Optional OTLP export, and `shutdown()` |
| `_asgi.py` | `instrument_asgi()` |

## Commands

```bash
uv run --all-extras scripts/check.sh          # everything below
uv run --all-extras scripts/check.sh lint     # ruff, ty, zizmor
uv run --all-extras scripts/check.sh test     # pytest; extra arguments are passed on
```

CI runs the same script in Docker. To do that yourself, or to try the package by
hand:

```bash
docker compose run --rm dev scripts/check.sh
docker compose up dev                         # demo site on http://localhost:8000
```

To test the built wheel against a real collector:

```bash
rm -rf dist && docker build --target dist --output dist .
docker compose --profile telemetry up -d --wait collector
docker compose --profile telemetry run --rm smoke
docker compose --profile telemetry down -v
```

To check the docs, as Read the Docs does:

```bash
uvx --with-requirements docs/requirements.txt --from sphinx sphinx-build -W docs /tmp/docs
```

## Rules

- **Never break a request.** Anything that calls OpenTelemetry or user code goes
  inside `fail_open()`. The application's own exceptions pass through unchanged.
- **Never record user data.** No paths, queries, headers, bodies or rejected
  input. Exception messages are the only exception, and `privacy_mode` leaves
  those out. `docs/privacy.md` makes promises about this, so keep it true.
- **Plain Django must work** without Ninja, DRF or the OpenTelemetry SDK. Only
  import those where they are needed.
- **Names are a public API.** People build dashboards and alerts on the span,
  metric, event and attribute names. The same goes for the setting names.
- **Wrap framework methods with `*args, **kwargs`** and look them all up before
  replacing any, so that a new release either works or is left untouched.
- Create threads on the first request, not at import. Servers fork.
- Test what a user would see: make a request, then look at what was recorded.
- Keep it small. Prefer deleting code to adding options.

When you change what a user sees, update `docs/`. When you support a new version
of a dependency, update `pyproject.toml`, the CI matrix and the README table.

## Releasing

1. Set the version in `pyproject.toml`, run `uv lock`, and merge to `main`.
2. Tag that commit `vX.Y.Z` and push the tag.

`release.yml` checks the tag, runs CI on it, and publishes the files that CI
tested. Versions like `v1.2.0rc1` go to TestPyPI, the rest to PyPI.

If a release fails for a reason outside the code, fix it on `main`, tag that
`vX.Y.Z-recovery`, and run `release.yml` by hand from the recovery tag with the
original tag as input.

## Repository settings

These live in GitHub, not in this repository, and can surprise you:

- Only administrators can create `v*` tags, and nobody can move or delete them.
- The `pypi` and `testpypi` environments only accept `v*` tags.
- Only listed actions may run, pinned to a full commit SHA. A new action must be
  added to the list first. `pypa/gh-action-pypi-publish` uses
  `actions/setup-python`, which is allowed at one SHA only, so check that entry
  when you update it.
- Dependabot waits seven days before proposing a new version, except for
  security fixes. It does not update the BuildKit image in the workflows.
