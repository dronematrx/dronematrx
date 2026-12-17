---
title: Contributing
slug: /developer/contributing
---

## Set up

Follow [Getting started](./getting-started.md), then install what the checks need:

```bash
cd frontend && npm install && npx playwright install chromium
```

Work on a branch and open a pull request against `main`. CI runs the checks below on every push.

## Checks

| What | Command | Needs |
|---|---|---|
| Backend | `cd backend && pytest -q` | database, NATS |
| Public API only | `pytest -q tests/test_sprint11_*.py` | database |
| Hardware bridge | `pytest hwbridge/tests -q` from the root | |
| Web application | `cd frontend && npm run lint && npm run typecheck && npm test` | |
| Browser tests | `npx playwright test -c playwright.ci.config.ts` | a seeded `dronematrx_e2e` database, see the file |
| Documentation | `cd docs-site && npm run build` | fails on broken links |
| Complete API workflow | `python scripts/verify_public_api.py --url … --simulate` | a running server, the simulation host |
| Stream latency | `python scripts/bench_stream.py --url …` | a running server |

The backend tests use their own database, `dronematrx_test`, and never touch your data. Tests that need the simulator skip themselves when it is not running.

## Rules of the code base

- **The backend decides.** Every rule is enforced there; the user interface only hides what would be refused.
- **Permissions** have names and live in one table, `backend/app/core/permissions.py`. Use `RequirePermission` (internal) or `Require` (public API), not role comparisons.
- **Every query is limited to the caller's organization.** A foreign resource is answered with 404. Add a test for that.
- **Business logic belongs in `services/`.** Routes validate, call a service and shape the answer.
- **Announce after commit.** To push something about a database change, use `after_commit` from `app/db/after_commit.py`.
- **Log no secrets**, and write an audit entry for changes that matter.
- **Never state a result that was not measured.** Reports and documentation contain only what was run.

## Change the database

```bash
cd backend
alembic revision -m "what it does"
alembic upgrade head && alembic downgrade -1 && alembic upgrade head
```

Export new models in `app/models/__init__.py`. Migrations that are already on `main` are not edited.

## Change the public API

1. Add the endpoint in `backend/app/api/v1`. Give it a `summary`, a response model, `responses=errors(…)` and a `Require(…)` gate.
2. Keep `/api/v1` compatible: add optional fields, do not remove or rename any.
3. Run `python scripts/export_openapi.py`. It refreshes `docs-site/openapi.json`, from which the API reference is generated. A test fails if you forget it.
4. A new event needs an entry in `EVENT_NAMES` (`services/public_events.py`) and a row in the table on the [WebSocket](./websocket.md#event-messages) page. A test checks that too.
5. Write tests: success, validation, missing permission, other organization.

## Change the documentation

Pages are Markdown files in `docs-site/docs`; `npm start` shows changes immediately.

- The API reference in `docs/developer/api` is generated. Do not edit it.
- Programs shown on the pages are the files in `docs-site/examples`.
- Commands in *Getting started* that are marked `ci` are executed by CI on a clean machine.
- Screenshots of the handbook are taken from the running application by `frontend/e2e/handbook.spec.ts`. Run it again after a change to a page, and never show passwords, keys or real people.
