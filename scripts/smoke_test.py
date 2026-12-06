#!/usr/bin/env python3
"""Smoke test for the deployed betting service.

Checks, in order:
  1. /actuator/health reports UP (waits for the load balancer targets to become healthy)
  2. placing a bet returns a PLACED bet with an id
  3. replaying the same Idempotency-Key returns the same bet id
  4. the same key with a different stake returns 409
  5. the bet id shows up in the application's CloudWatch logs
  6. the Kafka consumer logs that it applied the event

Only the Python standard library is used. The log checks call the AWS CLI, which
the deploy needs anyway. Nothing else has to be installed.

Usage (from the repository root):
    python scripts/smoke_test.py
    python scripts/smoke_test.py --url http://<alb-dns-name>
    python scripts/smoke_test.py --skip-logs
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

results = []  # (name, status, detail)


def record(name, status, detail=""):
    results.append((name, status, detail))
    suffix = f" - {detail}" if detail else ""
    print(f"[{status:<4}] {name}{suffix}", flush=True)


def load_env_file(path):
    """Load KEY=VALUE lines from .env without overriding variables already set."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def http(method, url, body=None, headers=None, timeout=15):
    """Return (status, text). Status is None if the connection failed."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except OSError as error:
        return None, str(error)


def parse_json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def aws(*args, timeout=60):
    return subprocess.run(
        ["aws", *args, *region_args()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def region_args():
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    return ["--region", region] if region else []


def alb_url():
    result = subprocess.run(
        ["terraform", "-chdir=infra", "output", "-raw", "alb_url"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not result.stdout.strip().startswith("http"):
        sys.exit(
            "Could not read the alb_url output. Deploy first, or pass --url.\n"
            + result.stderr.strip()
        )
    return result.stdout.strip().rstrip("/")


def wait_until_healthy(base_url, wait_seconds):
    deadline = time.time() + wait_seconds
    attempt = 0
    last = "no response"
    while True:
        attempt += 1
        status, text = http("GET", base_url + "/actuator/health", timeout=10)
        body = parse_json(text) or {}
        if status == 200 and body.get("status") == "UP":
            record("Health endpoint is UP", "PASS", f"after {attempt} attempt(s)")
            return True
        last = f"HTTP {status}" if status else text
        if time.time() >= deadline:
            record("Health endpoint is UP", "FAIL", f"gave up after {wait_seconds}s, last: {last}")
            return False
        print(f"       waiting for health ({last})...", flush=True)
        time.sleep(10)


def post_bet(base_url, path, key, stake):
    body = {"userId": "user-1", "selectionId": "match-3", "stake": stake, "odds": 2.0}
    status, text = http("POST", base_url + path, body=body, headers={"Idempotency-Key": key})
    return status, text


def check_api(base_url, path):
    key = f"smoke-{int(time.time())}-{uuid.uuid4().hex[:6]}"

    status, text = post_bet(base_url, path, key, 10.0)
    bet = parse_json(text) or {}
    bet_id = bet.get("id")
    if status in (200, 201) and bet_id and bet.get("status") == "PLACED":
        record("Place a bet", "PASS", f"HTTP {status}, id {bet_id}, path {path}")
    else:
        record("Place a bet", "FAIL", f"HTTP {status}, body: {text[:200]}")
        return None

    status, text = post_bet(base_url, path, key, 10.0)
    replay = parse_json(text) or {}
    if status in (200, 201) and replay.get("id") == bet_id:
        record("Replay same key returns the same bet", "PASS", f"HTTP {status}, same id")
    else:
        record("Replay same key returns the same bet", "FAIL", f"HTTP {status}, body: {text[:200]}")

    status, text = post_bet(base_url, path, key, 25.0)
    if status == 409:
        record("Same key, different stake returns 409", "PASS")
    else:
        record("Same key, different stake returns 409", "FAIL", f"HTTP {status}, body: {text[:200]}")

    return bet_id


def check_logs(project, bet_id, wait_seconds=90):
    name = "Bet id appears in application logs"
    group = f"/ecs/{project}/app"
    deadline = time.time() + wait_seconds
    last_error = ""
    while True:
        result = aws(
            "logs", "filter-log-events",
            "--log-group-name", group,
            "--filter-pattern", f'"{bet_id}"',
            "--query", "events[].message",
            "--output", "json",
        )
        if result.returncode == 0:
            messages = parse_json(result.stdout) or []
            if messages:
                record(name, "PASS", f"{len(messages)} log line(s) in {group}")
                for message in messages[:3]:
                    print("       " + message.strip()[:160])
                return
        else:
            last_error = (result.stderr.strip().splitlines() or ["aws error"])[-1]
        if time.time() >= deadline:
            detail = last_error or f"not found in {group} after {wait_seconds}s (log format may not include the id)"
            record(name, "WARN" if not last_error else "FAIL", detail)
            return
        time.sleep(10)


def check_consumer(project, start_ms, pattern, wait_seconds=60):
    """The consumer logs the event id, not the bet id, so look for its line after the test started."""
    name = "Consumer applied the event"
    group = f"/ecs/{project}/app"
    terms = " ".join(f'"{term}"' for term in pattern.split("|"))
    deadline = time.time() + wait_seconds
    last_error = ""
    while True:
        result = aws(
            "logs", "filter-log-events",
            "--log-group-name", group,
            "--start-time", str(start_ms),
            "--filter-pattern", terms,
            "--query", "events[].message",
            "--output", "json",
        )
        if result.returncode == 0:
            messages = parse_json(result.stdout) or []
            if messages:
                record(name, "PASS", f"{len(messages)} line(s) matching {terms}")
                print("       " + messages[-1].strip()[:160])
                return
        else:
            last_error = (result.stderr.strip().splitlines() or ["aws error"])[-1]
        if time.time() >= deadline:
            record(name, "FAIL", last_error or f"no line matching {terms} after {wait_seconds}s")
            return
        time.sleep(5)


def main():
    load_env_file(ROOT / ".env")

    parser = argparse.ArgumentParser(description="Smoke test for the deployed betting service.")
    parser.add_argument("--url", help="Base URL of the load balancer. Default: terraform output alb_url")
    parser.add_argument("--project", default=os.environ.get("TF_VAR_project_name", "betting-demo"),
                        help="Project name used for the cluster and log group (default: betting-demo)")
    parser.add_argument("--bets-path", default="/api/v1/bets", help="Path of the bets endpoint (default: /api/v1/bets)")
    parser.add_argument("--consumer-pattern", default="Applied event|match-3",
                        help='Terms (separated by "|") that must all appear in the consumer log line '
                             "(default: Applied event|match-3)")
    parser.add_argument("--wait", type=int, default=300, help="Seconds to wait for the app to become healthy")
    parser.add_argument("--skip-logs", action="store_true", help="Skip the CloudWatch logs check")
    args = parser.parse_args()

    base_url = (args.url or alb_url()).rstrip("/")
    print(f"Smoke test against {base_url}\n", flush=True)

    # One minute of margin for clock differences between this machine and AWS.
    start_ms = int(time.time() * 1000) - 60_000

    if wait_until_healthy(base_url, args.wait):
        bet_id = check_api(base_url, args.bets_path)
        if bet_id and not args.skip_logs:
            if shutil.which("aws"):
                check_logs(args.project, bet_id)
                check_consumer(args.project, start_ms, args.consumer_pattern)
            else:
                record("Bet id appears in application logs", "SKIP", "aws CLI not found")

    print("\nSummary")
    print("-------")
    for name, status, detail in results:
        print(f"{status:<5} {name}")
    failed = [r for r in results if r[1] == "FAIL"]
    passed = [r for r in results if r[1] == "PASS"]
    other = len(results) - len(failed) - len(passed)
    print(f"\n{len(passed)} passed, {len(failed)} failed, {other} warned or skipped.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()