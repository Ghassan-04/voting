# seed-data

Load-test tool: creates 3,000 throw-away users (configurable), each of whom signs up and casts one vote in an open poll. (Votes now require an account and are limited to one per user per poll, so one user per vote is needed.)
Replacement for the missing original; same purpose, standard library only (Python 3.10+).

```bash
python3 seed.py                                   # 3000 votes to localhost:8080
SEED_URL=http://vote:8080 SEED_POLL_ID=1 python3 seed.py   # inside the compose network (SEED_URL is now the BASE url)
python3 seed.py --votes 500 --concurrency 10 --split-a 70
```

Raise `RATE_LIMIT_PER_MINUTE` on the vote service first, or sign-ups are throttled with 429.

Settings: `SEED_URL`, `SEED_POLL_ID`, `SEED_VOTES`, `SEED_CONCURRENCY`, `SEED_TIMEOUT`, `SEED_PERCENT_A` (see `.env.example`).

Exit code is `0` only if every vote returned `202`, so it works as a CI smoke test.
After it finishes, `curl localhost:8081/api/results` should show a total that grew by the number of votes sent.
