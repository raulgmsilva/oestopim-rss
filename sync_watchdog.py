"""Independent, bounded schedule recovery. No Wix access or credential changes."""
import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

NAME = "Sincronização editorial"
FAILURES = {"failure", "cancelled", "timed_out", "action_required", "startup_failure"}

def decision(runs, now):
    main = [r for r in runs if r.get("name") == NAME]
    active = [r for r in main if r.get("status") != "completed"]
    if active:
        return False, "active_or_pending:" + ",".join(str(r["id"]) for r in active)
    if not main:
        return False, "no_history_confirmed"
    latest = max(main, key=lambda r: r.get("run_started_at") or r["created_at"])
    started = datetime.fromisoformat((latest.get("run_started_at") or latest["created_at"]).replace("Z", "+00:00"))
    minutes = (now - started).total_seconds() / 60
    due = latest.get("conclusion") in FAILURES or minutes >= 30
    return due, f"latest={latest['id']} age_min={minutes:.1f} conclusion={latest.get('conclusion')}"

def self_test():
    now = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)
    def run(i, age, status="completed", conclusion="success"):
        return {"id": i, "name": NAME, "status": status, "conclusion": conclusion,
                "run_started_at": (now-timedelta(minutes=age)).isoformat(), "created_at": (now-timedelta(minutes=age)).isoformat()}
    assert decision([run(1, 31)], now)[0]
    assert not decision([run(1, 29)], now)[0]
    assert decision([run(1, 3, conclusion="failure")], now)[0]
    assert not decision([run(1, 45),run(2, 1, "queued", None)], now)[0]
    assert not decision([run(1, 45),run(2, 2, "in_progress", None)], now)[0]
    assert not decision([], now)[0]
    assert decision([run(1, 31), {"name":"Another workflow","id":9,"status":"in_progress"}], now)[0]
    print("WATCHDOG TESTS: 7/7 passed")

def api(path, body=None):
    token = os.environ["GH_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    req = Request(f"https://api.github.com/repos/{repo}/{path}",
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization": "Bearer " + token,
                           "Accept": "application/vnd.github+json",
                           "Content-Type": "application/json",
                           "X-GitHub-Api-Version": "2022-11-28"},
                  method="POST" if body is not None else "GET")
    with urlopen(req, timeout=20) as r:
        raw = r.read()
        return r.status, json.loads(raw) if raw else {}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    path = "actions/workflows/sync.yml/runs?per_page=100&branch=main"
    _, data = api(path)
    due, reason = decision(data["workflow_runs"], datetime.now(timezone.utc))
    print("WATCHDOG CHECK", reason)
    if not due or args.dry_run:
        return
    # Recheck just before dispatch. The primary workflow retains its own concurrency lock.
    _, data = api(path)
    due, reason = decision(data["workflow_runs"], datetime.now(timezone.utc))
    if not due:
        print("WATCHDOG SKIP", reason)
        return
    status, data = api("actions/workflows/sync.yml/dispatches", {"ref": "main"})
    if status not in (200, 201, 204):
        raise RuntimeError(f"Dispatch HTTP {status}")
    print("WATCHDOG DISPATCH ACCEPTED", status, data.get("workflow_run_id", "run ID not returned"))
if __name__ == "__main__":
    main()
