# Troubleshooting

All services log JSON, one object per line, to stdout.

| Symptom | Check |
|---|---|
| Vote page works but results never change | `redis-cli LLEN votes` growing? Worker not running or cannot reach Redis. `LLEN votes:processing` stuck above 0? Worker is retrying a failing DB insert: read its WARN logs. |
| Vote returns 503 | Redis unreachable from vote (`REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`); `GET /health` shows `redis: down`. |
| Result `/health` returns 503 | PostgreSQL unreachable or wrong credentials. |
| Worker exits immediately | Missing/invalid environment variable (message printed to stderr, exit code 1). |
| Worker logs "Operation 'insert vote' failed" repeatedly | DB down, bad credentials, or `db/init/001_create_votes.sql` not applied (`relation "votes" does not exist`). Votes stay queued, nothing is lost. |
| `votes:dead` has entries | `redis-cli LRANGE votes:dead 0 -1`: each entry has `reason` and the original `payload`. |
| "unknown command LMOVE" | Redis is older than 6.2. |
| Live updates stop in the browser | Behind a reverse proxy, WebSocket upgrade for `/socket.io/` must be allowed. Socket.IO falls back to long polling otherwise. |

Useful commands:

```bash
redis-cli LLEN votes; redis-cli LLEN votes:processing; redis-cli LLEN votes:dead
psql -h $POSTGRES_HOST -U $POSTGRES_USER -d $POSTGRES_DB -c "SELECT selected_option, count(*) FROM votes GROUP BY 1"
curl localhost:8080/health; curl localhost:8081/health; curl localhost:8081/api/results
```
