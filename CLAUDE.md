<!-- OPENSPEC:START -->
# OpenSpec Instructions

These instructions are for AI assistants working in this project.

Always open `@/openspec/AGENTS.md` when the request:
- Mentions planning or proposals (words like proposal, spec, change, plan)
- Introduces new capabilities, breaking changes, architecture shifts, or big performance/security work
- Sounds ambiguous and you need the authoritative spec before coding

Use `@/openspec/AGENTS.md` to learn:
- How to create and apply change proposals
- Spec format and conventions
- Project structure and guidelines

Keep this managed block so 'openspec update' can refresh the instructions.

<!-- OPENSPEC:END -->

# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

**Organizer** — a personal task & project organizer. A Django REST API backend (repo root) plus an
Angular single-page app (`frontend/`). The two were previously separate repos; the Angular app was
consolidated in-tree from the now-deprecated `organizer-ui` repository.

## Architecture

- **Backend** — Django 6 + Django REST Framework, single app `tasks`. Project package is `organizer/`.
  - Models (`tasks/models.py`): `TaskItem`, `Project`, `Tag`, `TaskComment`. Default `auth.User`
    (no custom user model — `AUTH_USER_MODEL` is intentionally commented out).
  - API (`tasks/views.py`, router in `organizer/urls.py`): DRF `ModelViewSet`s under `/api/`:
    `/api/task/`, `/api/tag/`, `/api/project/`, `/api/comments/`. Serializers live in
    **`tasks/api/serializers.py`** (not `tasks/serializers.py`). Filtering for tasks is in
    `tasks/filters.py` (`TaskFilterSet`, incl. the `contains` OR-filter and `tags` by slug).
  - There is one server-rendered template view, `MainAppView` at `/` (`tasks/templates/tasks/`).
- **Frontend** — Angular SPA in `frontend/` (NgModule-based). Talks to the API via
  `Authorization: Token <key>` (DRF TokenAuthentication). See `frontend/CLAUDE.md`.
- **MCP server** (`mcp_server/`) — an OAuth-protected Model Context Protocol server (Streamable
  HTTP) mounted at `/mcp`, letting LLM clients (Claude et al.) manage tasks/projects/tags/comments
  as tools. Built on the `mcp` SDK; tools reuse the DRF serializers + `TaskFilterSet` via a
  synchronous service layer (`mcp_server/service.py`), owner-scoped like the task API. Served under
  **ASGI** (`organizer/asgi.py` routes `/mcp` + the protected-resource metadata to the MCP app,
  `/ws/` to Channels, everything else to Django). See the Authentication section for the OAuth flow.
- **Notion sync** (`integrations/notion/`) — an optional two-way sync between a user's tasks and a
  Notion database. Organizer is an OAuth 2.0 **client** here (confidential, HTTP Basic at the token
  endpoint, no PKCE, no dynamic registration — the integration is registered by hand once). It
  **creates its own empty Notion database** rather than adopting one, so it owns the schema and the
  field mapping is near-total. Pinned to Notion API `2025-09-03`, so rows are addressed through
  `/v1/data_sources/{id}/…`. Syncing runs on Celery beat (`integrations.notion.sync_all`), plus
  `manage.py sync_notion` and a "Sync now" endpoint. Three things carry the design: **echo
  suppression** (a page whose `last_edited_by` is our own `bot_id` is our own write, so it is
  skipped), **watermark re-stamping after every write** (`changed_date` is `auto_now`, so without it
  the sync reads its own writes back forever), and Notion's **minute-rounded `last_edited_time`**
  (hence an overlapping pull window, idempotent applies, and an Organizer-wins tie-break for
  same-minute conflicts). Deletions made in Notion are only visible to the periodic **full
  reconciliation**. See `docs/notion.md`.
- **VolunHub sync** (`integrations/volunhub/`) — optional two-way sync of the tasks *assigned to* a
  user in VolunHub. Organizer is an OAuth 2.1 **public** client here (PKCE S256, no secret) that
  **registers itself** via RFC 7591 once per deployment + redirect URI, requesting exactly
  `mcp:tasks:read mcp:tasks:write` (fails closed otherwise — that scope set is what confines the
  token to VolunHub's tasks/projects API). Refresh tokens rotate with no reuse grace, so refreshes are
  serialized on the connection row. VolunHub doesn't timestamp status changes and has no
  changed-since filter, so every run reads the **full** assigned-task listing and does a **per-field
  three-way merge against a stored snapshot** (Organizer wins true conflicts; echo suppression falls
  out of the snapshot). It **never creates or deletes** upstream: tasks removed in VolunHub are kept
  and marked, local deletes leave a tombstone. VolunHub projects are auto-created as (global)
  `Project`s and can be merged into existing ones. VolunHub-linked tasks are excluded from the Notion
  sync. Celery beat `integrations.volunhub.sync_all`, `manage.py sync_volunhub`. See
  `docs/volunhub.md`.
- **Real-time task sync** — a WebSocket at `/ws/tasks/` (Django Channels) pushes `task.created` /
  `task.updated` / `task.deleted` events to a user's other open clients. Broadcasts come from
  **`TaskItem` model signals** (`tasks/signals.py`) on `transaction.on_commit`, so the REST API, the
  MCP server, Celery generation, and the admin all emit through one path; the consumer
  (`tasks/consumers.py`) authenticates from the socket's first message (the DRF token can't ride a WS
  handshake header). Fan-out is via a **Redis channel layer** (`CHANNELS_REDIS_URL`, default DB
  index `/1`); if Redis is down, broadcasts are logged and dropped and writes still succeed. The
  Angular side is a root `TaskEventsService` the task views subscribe to.

- **Deployment** — today: SSH workflows to a supervisor host (`docs/deployment.md`). Prepared:
  Coolify (`deploy/coolify/README.md`) — one `Dockerfile` with targets `app` (roles web / worker /
  beat / migrate via `deploy/docker/entrypoint.sh`) and `edge` (nginx with the Angular bundle +
  collected static baked in), stacked by `docker-compose.coolify.yml`. `DEPLOY_TARGET_PRODUCTION=coolify`
  switches the workflows over. When adding a backend URL prefix, add it to
  `deploy/docker/nginx/nginx.conf` **and** `frontend/ngsw-config.json`, or the SPA swallows it.

## Authentication

Two mechanisms:

1. **DRF Token** — login via dj-rest-auth at `/rest-auth/login/`, configured in
   `organizer/settings.py` `REST_FRAMEWORK`. The token payload is customized by `UserTokenSerializer`
   (`tasks/api/serializers.py`) returning `{key, user, role}` (wired via
   `REST_AUTH["TOKEN_SERIALIZER"]`). This is what the Angular app uses.
   Login, password reset and reset-confirm are throttled per client IP (`tasks/api/auth.py`; rates in
   `REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]`, counters in the Redis `CACHES` default, `NUM_PROXIES=1` = trust the
   rightmost `X-Forwarded-For` entry written by the edge nginx); the admin login has a small cache counter. Reset-confirm
   answers one identical error for a bad uid, unknown user or bad token. The `/ws/` router validates `Origin`
   against `ALLOWED_HOSTS`.
2. **OAuth 2.1 (MCP)** — `django-oauth-toolkit` is the authorization server for the `/mcp` endpoint:
   authorization-code + PKCE, opaque `read`/`write` access tokens, mounted at `/o/`. Discovery is
   served for MCP clients: RFC 8414 metadata at `/.well-known/oauth-authorization-server` and RFC
   7591 dynamic client registration at `/o/register/` (`mcp_server/oauth_views.py`); RFC 9728
   protected-resource metadata at `/.well-known/oauth-protected-resource` (by the MCP app). The MCP
   server introspects tokens in-process against the toolkit and maps them to a Django user
   (`mcp_server/auth.py`). The OAuth consent screen requires a logged-in Django user (`LOGIN_URL` →
   admin login). `MCP_BASE_URL` must be the public URL clients connect to.

All `/api/` endpoints require authentication (`IsAuthenticated` default permission); the `/mcp`
endpoint requires a valid OAuth bearer token.

## Commands

Python is managed with **uv** (not pip directly). The lockfile `uv.lock` is the source of truth;
`requirements.txt` is generated from it for the production pip deploy.

```bash
uv sync                                   # install/refresh the .venv from uv.lock
uv run python manage.py runserver         # WSGI dev server on :8000 (REST API + admin; NO /mcp)
uv run uvicorn organizer.asgi:application  # ASGI server — required for the /mcp endpoint
uv run python manage.py migrate           # apply migrations
uv run python manage.py makemigrations    # after model changes
uv run python manage.py test              # test suite
uv run ruff check .                       # lint  (config in pyproject.toml)
uv run ruff format .                      # format
uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt   # refresh prod reqs

uv run python manage.py sync_notion [--user <id>] [--full]   # Notion sync (docs/notion.md)
uv run python manage.py sync_volunhub [--user <id>]          # VolunHub sync (docs/volunhub.md)

# Frontend (see frontend/CLAUDE.md)
cd frontend && npm install && npm start   # ng serve on :4200
```

The MCP endpoint (`/mcp`) needs an **ASGI** server (`uvicorn`); `runserver` (WSGI) still serves the
REST API and admin. To connect an MCP client, add the server URL `<MCP_BASE_URL>/mcp` as a custom
connector — it discovers the OAuth server, registers dynamically, and prompts you to log in and
grant `read`/`write`. Tests: `manage.py test mcp_server`.

Configuration is read from a `.env` file at the repo root via **python-decouple** (see
`.env.example` for the keys: `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DB_*`, `CORS_ALLOWED_ORIGINS`,
`MCP_BASE_URL`, `OAUTH_*_TOKEN_TTL`, `CELERY_BROKER_URL`, `CHANNELS_REDIS_URL`, `NOTION_*`, `VOLUNHUB_*`,
`INTEGRATIONS_TOKEN_KEY`, `FRONTEND_BASE_URL`). Real OS environment
variables take precedence over the file, so prod/CI inject them directly. Postgres is the only
supported database (`psycopg` v3).

## Worktrees

Use `bin/wt` to create and tear down git worktrees — never run `git worktree add/remove`
directly. The wrapper provisions a **per-worktree Postgres DB** (seeded from your main DB via
`pg_dump`), a uv-managed in-tree `.venv` (`uv sync` from `uv.lock`; deps hardlinked from uv's
shared cache, so each worktree adds almost no disk), a fresh `.env` (patched `DB_NAME` +
`DB_TEST_NAME`), a generated `.envrc` that activates `$PWD/.venv`, and copies
`.claude/settings.local.json` so the agent keeps its permissions. Requires `uv` and `pg_dump`
on PATH.

- `bin/wt new <branch> [path]` — create (branches off **fresh `origin/develop`**; path defaults to
  `.claude/worktrees/<slug>`). Override the base with `WT_BASE_BRANCH=<branch> bin/wt new …`.
- `bin/wt rm <path> [--force]` — drop the DB + worktree (the in-tree `.venv` goes with the dir).
- `bin/wt sync [path]` — rebase the worktree branch onto fresh `origin/develop` and check the
  migration graph is single-leaf. **Run right before finalizing a PR**, then regenerate migrations.
- `bin/wt prune [--force]` — drop `<main_db>_*` Postgres DBs orphaned by worktrees removed without
  `wt rm`; dry-run unless `--force` (refuses if any live worktree's DB name is unresolvable).
- `bin/wt template <refresh|check>` — maintain a shared `<main_db>_test_template` Postgres DB so
  cold test-DB builds clone (`CREATE DATABASE … WITH TEMPLATE …`) instead of replaying every
  migration. `refresh` drops + recreates + migrates it; `check` prints whether it exists.
  `settings.py` honours `TEST_DB_TEMPLATE` via Django's `TEST["TEMPLATE"]`, and `bin/wt new`
  auto-sets that env var in new worktrees whenever the template is present. Refresh after new
  migrations land on `develop`.
- `bin/wt ls` — list worktrees.

The slug is the branch name lowercased with non-alphanumerics → `_`; it names the DB
`<main_db>_<slug>` and the test DB `test_<main_db>_<slug>`. After `cd`-ing into a worktree,
`direnv` activates its in-tree `.venv` automatically. `python-decouple` is anchored to
`BASE_DIR/.env` (see `settings.py`), so each worktree reads its own `.env` regardless of cwd — no
per-worktree DB collisions. `bin/wt` provisions the **backend** only; to run the Angular SPA from a
worktree, `cd frontend && npm install` there, and pass explicit ports when running servers
(`manage.py runserver 0.0.0.0:8001`, `ng serve --port 4300`) to avoid clashing with other worktrees.

## Conventions

- **Python/Django**: follow `.junie/guidelines.md` (PEP 8, 120-col, double quotes, isort, CBVs,
  `get_user_model()`, `__str__` + `Meta` on models). Lint/format with ruff before committing.
- When adding deps, edit `pyproject.toml` then run `uv lock` (or `uv add <pkg>`); never hand-edit
  `requirements.txt` — regenerate it with `uv export`.
- **Frontend**: see `frontend/CLAUDE.md`.

## Planning & specs (openspec)

**openspec (`openspec/`) is the single source of truth for requirements, plans, and tasks.** The old
`docs/{requirements,plan,tasks}.md` (R#/P# checklist) system has been removed — do not recreate it.

- Specs under `openspec/specs/` describe current, shipping behavior (the baseline): `task-management`,
  `project-management`, `tag-management`, `task-comments`, `authentication`, `web-frontend`.
- For any non-trivial change, scaffold a change proposal under `openspec/changes/<id>/`
  (proposal + tasks + spec deltas) instead of editing a baseline spec directly.
- Read `openspec/AGENTS.md` for the full workflow; run `openspec list` and
  `openspec validate --strict` to check your work.

## Data migration

Production runs the legacy 2017 `organize_*` schema. `tasks/management/commands/migrate_legacy.py`
moves a production dump into the current `tasks_*` schema — see `docs/data-migration.md`.
