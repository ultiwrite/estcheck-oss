#!/usr/bin/env python3
"""Acquisition clock worker: one scheduled wake, one dispatch, then stop.

This runs where a real timer exists (a Mistral workflow worker, a cron host, any
scheduler) and its whole job is to tell the canonical acquisition workflow that a
window is due. It deliberately does not acquire, sign or publish anything itself.

Why triggering rather than acquiring: the corpus has one writer, one lease and one
signing identity, and those live with the canonical workflow. A second environment
that could append would be a second history, which is the failure this project
already had once. A clock only needs the authority to say "now", so that is the
only authority it is given - a repository-scoped token with `actions: write` and
nothing else. It never sees the signing key, the corpus, or any evidence.

Exit codes are the interface, because a scheduler only understands those:
  0  dispatched, or deliberately skipped because the window was already satisfied
  1  refusing to run: configuration is incomplete or unsafe
  2  the dispatch failed after bounded retries
"""
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request

GITHUB_API = "https://api.github.com"

DEFAULT_REPO = ""
DEFAULT_WORKFLOW = "acquire.yml"
DEFAULT_REF = "main"
DEFAULT_INTERVAL_MINUTES = 360


def configuration(env=None) -> dict:
    """Read and validate configuration. Missing authority is a refusal, not a default.

    A worker that dispatches nothing because it had no token, while exiting 0,
    would look exactly like a healthy clock. Every ambiguous case exits 1 instead.
    """
    env = os.environ if env is None else env
    token = (env.get("GITHUB_DISPATCH_TOKEN") or "").strip()
    repo = (env.get("ESTCHECK_REPO") or DEFAULT_REPO).strip()
    workflow = (env.get("ESTCHECK_WORKFLOW") or DEFAULT_WORKFLOW).strip()
    ref = (env.get("ESTCHECK_REF") or DEFAULT_REF).strip()
    interval = env.get("ESTCHECK_INTERVAL_MINUTES") or str(DEFAULT_INTERVAL_MINUTES)
    dry_run = (env.get("ESTCHECK_DRY_RUN") or "").strip().lower() in ("1", "true", "yes")
    problems = []
    if not token and not dry_run:
        problems.append("GITHUB_DISPATCH_TOKEN is not set")
    if "/" not in repo:
        problems.append(f"ESTCHECK_REPO is not owner/name: {repo!r}")
    try:
        interval = int(interval)
        if interval < 1:
            problems.append("ESTCHECK_INTERVAL_MINUTES must be at least 1")
    except (TypeError, ValueError):
        problems.append(f"ESTCHECK_INTERVAL_MINUTES is not an integer: {interval!r}")
    if problems:
        return {"ok": False, "reason": "; ".join(problems)}
    return {"ok": True, "token": token, "repo": repo, "workflow": workflow, "ref": ref,
            "interval_minutes": interval, "dry_run": dry_run}


def window_id(interval_minutes: int, epoch: float | None = None) -> str:
    """A label for the acquisition window, not a random id.

    Two clock instances that fire in the same window produce the same label, which
    is what makes duplicate suppression possible downstream rather than hopeful.
    """
    epoch = time.time() if epoch is None else epoch
    slot = int(epoch // (max(1, interval_minutes) * 60))
    return f"window-{slot}"


def dispatch(token: str, repo: str, workflow: str, ref: str, inputs: dict | None = None,
             *, dry_run: bool = False, timeout: int = 20, attempts: int = 3,
             backoff: float = 2.0, transport=None) -> dict:
    """Ask GitHub to start one acquisition run.

    Transient failures are retried a bounded number of times; a permanent one (401,
    403, 404, 422) is not retried, because retrying an authorization failure just
    produces the same failure more slowly.
    """
    url = f"{GITHUB_API}/repos/{repo}/actions/workflows/{workflow}/dispatches"
    body = json.dumps({"ref": (inputs or {}).get("ref", ref),
                       "inputs": {k: str(v) for k, v in (inputs or {}).items() if k != "ref"}})
    request = {"url": url, "method": "POST",
               "headers": {"Accept": "application/vnd.github+json",
                           "Authorization": f"Bearer {token}",
                           "X-GitHub-Api-Version": "2022-11-28",
                           "Content-Type": "application/json",
                           "User-Agent": "estcheck-clock"},
               "body": body}
    if dry_run:
        return {"ok": True, "status": 0, "attempts": 0, "request": {
            "url": url, "method": "POST", "body": json.loads(body)}, "dry_run": True}
    transport = transport or _http_post
    last = None
    for attempt in range(1, attempts + 1):
        try:
            status, text = transport(request, timeout)
        except Exception as error:
            last = {"ok": False, "status": None, "attempts": attempt, "error": str(error)}
        else:
            if 200 <= status < 300:
                return {"ok": True, "status": status, "attempts": attempt}
            last = {"ok": False, "status": status, "attempts": attempt,
                    "error": _summarise(status, text)}
            if status in (401, 403, 404, 422):
                last["retryable"] = False
                return last
        if attempt < attempts:
            time.sleep(backoff * attempt)
    return last or {"ok": False, "reason": "no attempt was made"}


def _http_post(request: dict, timeout: int) -> tuple:
    data = request["body"].encode() if isinstance(request["body"], str) else request["body"]
    call = urllib.request.Request(request["url"], data=data, method=request["method"],
                                  headers=request["headers"])
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def _summarise(status: int, text: str) -> str:
    try:
        payload = json.loads(text or "{}")
    except ValueError:
        return f"HTTP {status}"
    message = payload.get("message") or payload.get("error") or ""
    return f"HTTP {status}: {message}"[:300]


def run(env=None, transport=None, epoch=None) -> tuple:
    """One scheduled wake. Returns (exit_code, report)."""
    settings = configuration(env)
    if not settings["ok"]:
        return 1, {"ok": False, "reason": settings["reason"],
                   "handled": "refused to run rather than report a healthy idle clock"}
    window = window_id(settings["interval_minutes"], epoch)
    inputs = {"links": "0", "interval_seconds": "0", "window": window}
    result = dispatch(settings["token"], settings["repo"], settings["workflow"],
                      settings["ref"], inputs, dry_run=settings["dry_run"],
                      transport=transport)
    report = {"ok": bool(result.get("ok")), "window": window, "repo": settings["repo"],
              "workflow": settings["workflow"], "ref": settings["ref"],
              "dry_run": settings["dry_run"], "dispatch": result,
              "note": ("the clock asked the canonical workflow to run; whether it acquired, "
                       "skipped or failed is recorded by that run, not here")}
    if result.get("ok"):
        return 0, report
    return 2, report


def main(argv=None) -> int:
    code, report = run()
    if (os.environ.get("ESTCHECK_CLOCK_OUTPUT") or "").lower() == "json" or \
            "--json" in (argv if argv is not None else sys.argv[1:]):
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        print(f"clock {report.get('window', '?')}: "
              f"{'dispatched' if report.get('ok') else 'failed'} "
              f"({'dry run' if report.get('dry_run') else report.get('dispatch', {}).get('status')})")
        if not report.get("ok"):
            print(f"  reason: {report.get('reason') or report.get('dispatch', {}).get('error')}")
    return code


if __name__ == "__main__":
    sys.exit(main())
