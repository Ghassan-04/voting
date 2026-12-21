# Configuration (environment variables)

No credentials are hardcoded anywhere. `POSTGRES_PASSWORD` is required by worker and result (they refuse to start without it). Each service folder has a `.env.example`. The services do **not** load `.env` files themselves; export the variables in your shell or inject them from your platform.

## Shared settings (must match across services)

| Variable | Used by | Default | Notes |
|---|---|---|---|
| `REDIS_HOST` | vote, worker | `localhost` | |
| `REDIS_PORT` | vote, worker | `6379` | |
| `REDIS_PASSWORD` | vote, worker | *(none)* | Optional |
| `REDIS_DB` | vote, worker | `0` | |
| `REDIS_QUEUE_NAME` | vote, worker | `votes` | Worker also uses `<name>:processing` and `<name>:dead` |
| `POSTGRES_HOST` | worker, result | `localhost` | |
| `POSTGRES_PORT` | worker, result | `5432` | |
| `POSTGRES_DB` | worker, result | `votes` | |
| `POSTGRES_USER` | worker, result | `postgres` | Prefer dedicated roles |
| `POSTGRES_PASSWORD` | worker, result | **required** | |
| `POSTGRES_POOL_MAX` | worker, result | `5` | Max pooled connections per process |
| `POSTGRES_SSL` | worker, result | `false` | `true` = TLS without certificate verification |
| `OPTION_A_LABEL` | vote, result | `Cats` | Display names only |
| `OPTION_B_LABEL` | vote, result | `Dogs` | Display names only |
| `LOG_LEVEL` | all | `INFO` | vote: DEBUG/INFO/WARNING/ERROR; result: debug/info/warn/error; worker: Trace/Debug/Information/Warning/Error |

## Service-specific

| Variable | Service | Default | Notes |
|---|---|---|---|
| `VOTE_PORT` | vote | `8080` | Port for `python wsgi.py`; with gunicorn use `-b` |
| `RESULT_PORT` | result | `8081` | |
| `RESULT_POLL_INTERVAL_MS` | result | `1000` | DB poll interval |
| `WORKER_POLL_INTERVAL_MS` | worker | `250` | Sleep when the queue is empty |
| `WORKER_RETRY_INITIAL_DELAY_MS` | worker | `1000` | First retry wait, doubles each time |
| `WORKER_RETRY_MAX_DELAY_MS` | worker | `30000` | Backoff cap |

## Test-only

| Variable | Purpose |
|---|---|
| `INTEGRATION_TESTS=1` | Enables the worker's real Redis/PostgreSQL tests |
| `POSTGRES_PASSWORD` set | Enables the result service's PostgreSQL integration tests |
| Redis reachable | Vote integration test runs automatically, otherwise it is skipped |
