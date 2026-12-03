# Observability assets

`prometheus-rules.yml` and `grafana-dashboard.json` are reference assets for
running the AI Node Service in a production-like environment.

## Scrape configuration

The service exposes Prometheus text metrics at:

```text
GET /metrics
```

Example scrape job:

```yaml
scrape_configs:
  - job_name: ai-node-service
    metrics_path: /metrics
    static_configs:
      - targets: ["ai-node-service:8000"]
```

Readiness can be probed separately with a blackbox exporter:

```yaml
  - job_name: ai-node-readyz
    metrics_path: /probe
    params:
      module: [http_2xx]
    static_configs:
      - targets: ["http://ai-node-service:8000/readyz"]
    relabel_configs:
      - source_labels: [__address__]
        target_label: __param_target
      - source_labels: [__param_target]
        target_label: instance
      - target_label: __address__
        replacement: blackbox-exporter:9115
```

## Metrics

| Metric | Type | Meaning |
|---|---|---|
| `http_requests_total` | counter | HTTP requests by route, method, status |
| `http_request_duration_seconds_count` / `_sum` | summary | HTTP latency |
| `db_queries_total` | counter | PostgreSQL queries by operation/status |
| `db_query_duration_seconds_count` / `_sum` | summary | PostgreSQL query latency |

When OpenTelemetry export is enabled, the service also emits `http.request`,
`graph.attempt`, and `db.query` spans plus OTel counters/histograms.

## Alerts

Load the rules into Prometheus:

```yaml
rule_files:
  - /etc/prometheus/rules/dw-ai-node/*.yml
```

The included alerts cover scrape failure, readiness failure, HTTP 5xx ratio,
HTTP latency, PostgreSQL latency/errors, and no traffic.

## Dashboard

Import `grafana-dashboard.json` and select your Prometheus datasource with UID
`prometheus` (or update the panel datasource UIDs after import).
