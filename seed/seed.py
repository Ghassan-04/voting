#!/usr/bin/env python3
"""Load test: create N throw-away voters and have each cast ONE vote in a poll.

Because the vote service now requires an account and allows one vote per user per poll,
every simulated vote needs its own user: this script signs each one up, then votes.

Standard library only, so the image needs no pip install step.
Settings come from environment variables (or the matching CLI flags).

Before a big run raise the sign-up throttle on the vote service, e.g. RATE_LIMIT_PER_MINUTE=100000,
otherwise it (correctly) answers 429. Test users are named seed_<run id>_<n>; suspend or ignore them afterwards.
"""
import argparse
import http.cookiejar
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        sys.exit(f"{name} must be an integer")


def call(opener, method, url, body=None, csrf=None, timeout=10):
    headers = {"Content-Type": "application/json"}
    if csrf:
        headers["X-CSRF-Token"] = csrf
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as res:
            return res.status, json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except Exception:
        return 0, {}  # connection error / timeout


def one_voter(base, poll_id, option_id, run_id, n, timeout):
    """Sign up (which also logs in) and cast one vote. Returns the status code of the step that failed, or 202."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    status, me = call(opener, "GET", f"{base}/api/me", timeout=timeout)
    if status != 200:
        return status
    name = f"seed_{run_id}_{n}"
    status, body = call(opener, "POST", f"{base}/signup", csrf=me["csrf_token"], timeout=timeout,
                        body={"username": name, "email": f"{name}@seed.invalid", "password": uuid.uuid4().hex + "Aa1!"})
    if status != 201:
        return status
    status, _ = call(opener, "POST", f"{base}/polls/{poll_id}/vote", csrf=body["csrf_token"],
                     body={"option_id": option_id}, timeout=timeout)
    return status


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default=os.environ.get("SEED_URL", "http://vote:8080"), help="base URL of the vote service")
    p.add_argument("--poll-id", type=int, default=env_int("SEED_POLL_ID", 1))
    p.add_argument("--votes", type=int, default=env_int("SEED_VOTES", 3000))
    p.add_argument("--concurrency", type=int, default=env_int("SEED_CONCURRENCY", 20))
    p.add_argument("--timeout", type=int, default=env_int("SEED_TIMEOUT", 10))
    p.add_argument("--split-a", type=int, default=env_int("SEED_PERCENT_A", 50),
                   help="percent of votes for the poll's FIRST option (the rest are spread over the others)")
    a = p.parse_args()
    base = a.url.rstrip("/")

    status, poll = call(urllib.request.build_opener(), "GET", f"{base}/api/polls/{a.poll_id}", timeout=a.timeout)
    if status != 200 or poll.get("status") != "open":
        sys.exit(f"Poll {a.poll_id} must exist and be open (got HTTP {status}, status={poll.get('status')!r}).")
    ids = [o["id"] for o in poll["options"]]
    chosen = [ids[0] if random.random() * 100 < a.split_a or len(ids) == 1 else random.choice(ids[1:]) for _ in range(a.votes)]
    run_id = uuid.uuid4().hex[:6]
    print(f"Poll {a.poll_id} '{poll['title']}': sending {a.votes} votes (one new user each) to {base} "
          f"with {a.concurrency} workers...", flush=True)

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=a.concurrency) as pool:
        codes = list(pool.map(lambda t: one_voter(base, a.poll_id, t[1], run_id, t[0], a.timeout), enumerate(chosen)))
    elapsed = time.monotonic() - start

    status = Counter(codes)
    ok = status.get(202, 0)
    print(f"Done in {elapsed:.1f}s ({a.votes / elapsed:.0f} votes/s)")
    print("Votes per option id:", dict(sorted(Counter(chosen).items())))
    print("Status codes:", dict(sorted(status.items())), "(0 = connection error, 429 = raise RATE_LIMIT_PER_MINUTE)")
    print(f"Accepted (202): {ok}/{a.votes}")
    return 0 if ok == a.votes else 1


if __name__ == "__main__":
    sys.exit(main())
