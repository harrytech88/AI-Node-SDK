# Operations runbook — AI Node Service / sample DW

## 1. Topology

```text
Flowable BPMN ── External Job API ──► flowable-worker (N replicas)
                                        │
Browser/Platform ── HTTPS ──► ai-node-service (N replicas)
                                        │
                     ┌──────────────────┴──────────────────┐
                     │                                     │
             Postgres dw_* ledger               Postgres LangGraph checkpoints
                     │                                     │
              evaluation outbox                  object storage / artifacts
```

Both service roles run the same image; the API role starts the HTTP app, the
worker role runs `ai-node-service flowable-worker`. All replicas must share the
same Postgres database and checkpoint store. Only one DW package is deployed per
service.

## 2. Health and readiness

- `GET /healthz`: process liveness only.
- `GET /readyz`: package loaded, store reachable, checkpoint backend configured.
  A failed startup (invalid manifest/config/Graph compilation) leaves readiness
  false and logs a safe reason. Kubernetes should use `/readyz` as startup and
  readiness probe, `/healthz` as liveness.

## 3. Stuck or suspicious executions

Find state (safe metadata only; no business payload):

```sql
SELECT execution_id, graph_id, status, attempt_count, current_attempt_id,
       error_code, error_retryable, suspended_at, expires_at, lease_until,
       updated_at
FROM dw_executions
WHERE status IN ('RUNNING','RESUME_PENDING','WAITING_EXTERNAL','WAITING_HUMAN')
ORDER BY updated_at;
```

Stale attempts are reaped automatically: `RUNNING` with an expired lease becomes
`FAILED / RECOVERY_ABANDONED` and a new Flowable attempt can retry when
`error_retryable=true`.

- **RUNNING forever with no lease progress**: check the pod logs for the attempt,
  then cancel via API. Do not delete checkpoint rows while the execution is
  active.
- **WAITING beyond business SLA**: Flowable timers/escalations should own the
  business decision. To stop the AI execution, `POST /v1/executions/{id}/cancel`.
  Expiry alone does not resume a Graph.
- **RESUME_PENDING stuck**: only one atomic claim can win; if the claimant died,
  the recovery loop reaps the expired lease. Inspect `lease_until`.

## 4. Duplicate events

Symptoms: event response `outcome=duplicate`, inbox row status `DUPLICATE`, or a
second event with an already-`CONSUMED` correlation.

```sql
SELECT event_id, correlation_id, event_type, status, attempts, last_error,
       received_at, processed_at
FROM dw_event_inbox
ORDER BY received_at DESC LIMIT 50;
```

Duplicates are expected under at-least-once delivery. Do not manually re-dispatch
a `DUPLICATE` event. If an event is `QUARANTINED`, verify correlation id, event
type and expiry; fix the source/contract, then submit a new event id if the
business process should continue. Never edit a checkpoint to force a resume.

## 5. Checkpoint failures

- If LangGraph checkpoint persist/load fails, the service reports a technical
  error. A suspension is **not** acknowledged unless checkpoint and coordination
  metadata are durable.
- Check Postgres connectivity/latency and disk. Confirm the `checkpoints` tables
  exist (`AsyncPostgresSaver.setup()` runs at startup when `checkpoint.setup=true`).
- After restoring Postgres, retry via Flowable policy or a new authenticated
  event. Never mark an execution completed without a checkpoint.

## 6. Flowable redelivery, locks and retries

- Flowable 7.1 external jobs are acquired with a lock duration; there is no
  extension endpoint. Set `flowable.lock_seconds` comfortably above
  `runtime.attempt_deadline_seconds` and the shutdown grace period.
- Legacy `external_task` mode renews locks only while processing; it stops before
  suspension.
- Business errors use `bpmnError` with the declared error code; technical errors
  use `fail` with bounded retries. A business rejection is not a technical retry.
- Ambiguous completion acknowledgement: reconcile by `execution_id`/attempt
  identity before repeating side effects. There is no exactly-once guarantee.

## 7. Dependency outage

| Dependency | Impact | Action |
|---|---|---|
| Postgres | No durable claim/suspend/event acceptance | Fail readiness; restore DB; events stay durably in inbox if already accepted |
| LLM Gateway | `LLM_ERROR` (retry posture per provider response) | Check gateway; retry only through configured layers |
| MCP platform | `TOOL_ERROR`; unauthorized is permanent | Verify package allowlist and platform permission |
| Flowable | Worker cannot fetch/complete | Stop worker; restore Flowable; reconcile redeliveries |
| OTel collector | Telemetry dropped, business unaffected | Restore collector; logs still carry execution ids |
| Evaluation sink | Outbox grows, business unaffected | Restore sink; publisher drains pending rows |
| Artifact store | `RESOURCE_ERROR` | Restore storage/credentials; never embed binary in Flowable variables |

## 8. Retention and cleanup

`events.retention_days` is the documented retention input. Only delete records for
terminal executions after the retention period and after confirming no active
correlation references them. LangGraph checkpoint cleanup is delegated to
LangGraph's retention facilities; do not delete a checkpoint still referenced by
`WAITING_*` or `RUNNING` executions.

Example terminal cleanup (schedule outside business peaks):

```sql
-- Inspect first.
SELECT execution_id, status, updated_at FROM dw_executions
WHERE status IN ('COMPLETED','FAILED','BUSINESS_ERROR','CANCELLED','EXPIRED')
  AND updated_at < now() - interval '30 days';

-- Deleting an execution cascades attempts/correlations; checkpoints are separate.
```

## 9. Package rollout / incompatible suspended executions

Before deploying a new package version:

1. List waiting executions and their `package_version`/`compatibility_id`.
2. Drain or complete them, or explicitly cancel/expire per business policy.
3. Never silently resume incompatible state. Resume fails safely with
   `PACKAGE_INCOMPATIBLE` and leaves checkpoint data untouched for operator
   migration.
4. Back up Postgres before migration. Restore drills must include both `dw_*`
   tables and LangGraph checkpoint tables.

## 10. Security checklist

- Event secret and auth headers are injected from secrets, never YAML defaults.
- Raw prompts/responses/business payloads are not logged by default.
- Artifact URIs are authorized and size-limited; no public object URLs.
- Tool allowlists and platform permissions are unchanged by the SDK.
- Run containers non-root, read-only root filesystem, dropped capabilities.
- Rotate LLM/MCP/Flowable/event secrets; restart to apply (no hot reload).

## 11. Graceful shutdown

On SIGTERM, the API/roles stop fetching, stop recovery acquisition, drain active
attempts up to `runtime.shutdown_grace_seconds`, and close clients. Suspended
executions already have durable checkpoint/correlation records and are untouched.
Never acknowledge a Flowable task before its suspension metadata is committed.

## 12. Useful commands

```bash
# compose
docker compose --profile app logs -f ai-node-service
docker compose --profile flowable logs -f flowable-worker

# execution metadata
curl -s localhost:8000/v1/executions?limit=20 | jq

# readiness
curl -s localhost:8000/readyz | jq

# offline evaluation
uv run ai-node-service eval \
  --config example/dw.yaml \
  --graph failure-demo \
  --dataset example/tests/datasets/failure_demo.jsonl
```
