# Operations guide

This covers the operational endpoints and background jobs of the JP-USD file-pool service. It applies to the userspace reference engine only, not to any kernel/Storport component.

## Health and metrics

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /api/health` | none | Liveness probe. Returns only `{"status":"ok","version":...}`. |
| `GET /api/metrics` | bearer token | Prometheus text format: member count/online/free bytes, objects by state, committed bytes, audit-chain validity, scrub state. |

Example Prometheus scrape (the token goes in `authorization`):

```yaml
scrape_configs:
  - job_name: jp-usd
    metrics_path: /api/metrics
    authorization:
      credentials_file: C:\Users\you\.jp-usd\control.token
    static_configs:
      - targets: ['127.0.0.1:8765']
```

Suggested alerts: `jpusd_audit_valid == 0`, `jpusd_members_online < jpusd_members`, `jpusd_scrub_last_unhealthy_objects > 0`, and an old `jpusd_scrub_last_finished_timestamp_seconds`.

## Integrity scrub

A scrub re-hashes every copy of every committed object and compares it with the recorded SHA-256. Objects still `PREPARING` are skipped (run recovery first).

- On demand: `POST /api/scrub` (optional body `{"auto_repair": true}`) starts a background scrub and returns `202`; `409` means one is already running. `GET /api/scrub` reports `running`, `last_result`, `last_error`.
- Scheduled: start the service with `--scrub-interval <seconds>`; add `--scrub-auto-repair` to heal damaged copies from healthy ones automatically.
- Auto-repair reuses the same routine as the `repair` command: it only copies from a verified-good replica and never recreates an unmounted member root. Objects with no healthy copy are listed under `unrepairable` and need a restore from backup.
- Every completed scrub appends a `scrub_completed` entry to the hash-chained audit log.

A scrub reads all data, so schedule it for quiet hours on large pools.

## Authentication throttling

Five invalid bearer tokens from one client within 60 seconds cause a 60-second lockout (`429` with `Retry-After`). A valid token resets the counter. Requests with no token at all (`401`) are not counted.

## Console hardening

The browser console is served with a restrictive `Content-Security-Policy` (no external resources, no framing, no form posts), `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`.
