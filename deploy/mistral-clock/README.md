# The acquisition clock

One scheduled wake, one dispatch, then stop. This directory is everything needed to
put EstCheck's acquisition on a real timer. It is **prepared, not deployed**: nobody
in the agent environment can complete `mistral login`, so activation needs one
human step.

## What it does, and what it is deliberately not allowed to do

`worker.py` asks GitHub to start one `acquire.yml` run and exits. It has no access to
the corpus, the ledger, the signing key or any evidence. The authority it needs is a
repository-scoped token with `actions: write` — nothing else.

That separation is the design, not a shortcut. The corpus has one writer, one lease
and one signing identity. An environment that could append would be a second
history, and this project already produced a fork that way once. A clock only needs
to say "now", so "now" is the whole of its authority.

## Activation

```bash
# 1. authenticate (this is the step that needs a human, with a browser)
mistral login
mistral context show          # confirm organization and workspace

# 2. scaffold a tiny app around this worker
mistral init estcheck-clock --preset app
cp deploy/mistral-clock/worker.py <app>/server/worker.py

# 3. the fine-grained PAT: repository your-org/your-estcheck-repo,
#    permission "Actions: Read and write", nothing else
#    set it on the platform (Studio secrets), never in the repository

# 4. push, then deploy from the app directory
git push origin main
mistral deploy --organization <org> --name estcheck-clock

# 5. schedule it
#    MCP: create_workflow_schedule(workflow="estcheck-clock", cron="17 */6 * * *")
```

Until step 4 succeeds, nothing is scheduled and nothing is claimed to be scheduled.

## Configuration

| Variable | Required | Meaning |
|---|---|---|
| `GITHUB_DISPATCH_TOKEN` | yes | fine-grained PAT, **Actions: Read and write** on your EstCheck repository |
| `ESTCHECK_REPO` | yes | target repository in `owner/repo` format (e.g. `your-org/your-estcheck-repo`) |
| `ESTCHECK_WORKFLOW` | no | defaults to `acquire.yml` |
| `ESTCHECK_REF` | no | defaults to `main` |
| `ESTCHECK_INTERVAL_MINUTES` | no | defaults to `360`; sets the window label |
| `ESTCHECK_DRY_RUN` | no | `1` builds and prints the request without sending it |
| `ESTCHECK_CLOCK_OUTPUT` | no | `json` for a machine-readable report |

The signing seed is **not** on this list. It never leaves the canonical workflow
cache, and a clock that could sign would be a second signing authority.

## Behaviour you can rely on

- **Exit 0** dispatched, or the window was already satisfied.
- **Exit 1** refused: a missing token or malformed config is reported as a failure,
  never as a quiet idle. An idle-looking clock with no authority is worse than an
  obviously broken one.
- **Exit 2** the dispatch failed after bounded retries.
- Authorization failures (401/403/404/422) are **not** retried; transient ones are,
  at most three attempts.
- Duplicate wakes in one window share a label (`window-<slot>`), so two clock
  instances cannot silently double the cadence. Duplicate suppression downstream is
  the GitHub `concurrency: estcheck-acquire` group plus the in-cycle idempotency.

## Cost

A wake is one API call. The acquisition run it triggers is the existing bounded
cycle (about ten seconds), so six-hourly scheduling costs roughly **four runner
minutes a day** — nothing like the self-dispatch chain, which has to hold a runner
open to wait.

## Stopping it

`mistral_mcp_pause_workflow_schedule` suspends automatic runs; deleting the schedule
removes them. Neither touches accumulated history. The worker holds no state, so
stopping the clock can never lose evidence — it can only delay new observations.

## If the token is not available

The bounded self-dispatch fallback in `.github/workflows/acquire.yml` still works:
`gh workflow run acquire.yml -f links=4 -f interval_seconds=18000` starts five
acquisition slots about five hours apart that terminate on their own. It costs
runner time to wait, which is why it is not left running.

## Verifying it is actually working

A scheduled trigger is not a scheduled acquisition. After activating, confirm:

1. `gh run list --event workflow_dispatch` shows a run at the cron time.
2. That run's cycle report shows `ok: true` and a new head.
3. `custody-latest` advanced and `fully_authenticated` is true.
4. `estcheck` status reports the new window.
