# latency-lens

Dependency-free tools for turning request timing events into inspectable route
summaries. The first increment reads JSON Lines events and reports count,
median, nearest-rank p95, maximum latency, and error rate for each route.

Each input line must contain `route`, `duration_ms`, and `status`.
The loader requires a string route, numeric duration, and integer status. It
rejects strings and booleans in numeric fields rather than coercing them.
Directly constructed `RequestEvent` values follow the same type checks.
Duplicate JSON fields are rejected because taking the last value can silently
change a route, duration, or status.

```json
{"route":"GET /items","duration_ms":12.4,"status":200}
```

```bash
PYTHONPATH=src python3 -m latency_lens requests.jsonl
PYTHONPATH=src python3 -m latency_lens requests.jsonl --budget-ms 250 --minimum-samples 20
PYTHONPATH=src python3 -m latency_lens requests.jsonl --budget-ms 250 --budget-scope non_error
PYTHONPATH=src python3 -m latency_lens requests.jsonl --budget-ms 250 --budget-scope error
PYTHONPATH=src python3 -m latency_lens requests.jsonl --budget-ms 250 --budget-scope client_error
PYTHONPATH=src python3 -m latency_lens requests.jsonl --route 'GET /items' --budget-ms 250
PYTHONPATH=src python3 -m unittest discover -s tests
```

The output is descriptive. It does not establish an SLO or statistical
significance, and low-volume routes should be interpreted cautiously.
`--route` selects one exact route name before aggregation and budget evaluation.
It returns an empty array when no event matches. Route names should be stable
templates (for example, `GET /items/:id`) rather than individual request URLs;
otherwise the sample count for each route may be too small to interpret.
Optional budget evaluation always uses a caller-supplied threshold and reports
`insufficient_samples` until the configured sample floor is reached.
It also reports signed `headroom_ms` (budget minus observed p95) and
`utilization` (observed p95 divided by the budget). A negative headroom or
utilization above 1 indicates a breach. These values are descriptive even when
the status is `insufficient_samples`; the sample status remains the confidence
guardrail.

Client-error (4xx) and server-error (5xx) counts and rates are reported
separately. The raw counts keep small denominators visible, while the rates aid
comparison across routes. This keeps caller mistakes from being silently
merged with service failures.
Each route also reports the count, median, and nearest-rank p95 for non-error
responses (status below 400). Those fields are `null` when a route has no
non-error observations. Budget evaluation uses all responses by default;
`--budget-scope non_error` instead uses the non-error count and p95. This can
separate successful-response latency from error-path behavior, but both scopes
should be inspected rather than using one to conceal the other.

Error responses (status 400 and above) also have their own count, median, and
nearest-rank p95. These fields are `null` when no error was observed. Summaries
also include a server-error-only p95, which is `null` when no 5xx response was
observed. This keeps slow 4xx responses from obscuring the 5xx tail while
retaining the broader error view. Error latency can be unusually short because
a request failed early, or unusually long because it timed out; it describes
the failure path but does not by itself
identify the cause or severity of a failure.
`--budget-scope error` evaluates the caller-supplied threshold against only
error-response count and p95. It reports `insufficient_samples` when no errors
or too few errors were observed. This can characterize a failure path, but it
does not make errors acceptable or turn their latency into a service objective.
`--budget-scope server_error` narrows that evaluation to 5xx responses. The
summary also includes their median latency. A route with no 5xx observations
reports `insufficient_samples`; a fast error path is still an error.
`--budget-scope client_error` evaluates 4xx responses separately, using their
own count and nearest-rank p95. The summary includes their median too. A route
with no 4xx responses reports `insufficient_samples`; this scope helps inspect
caller-error behavior without mixing it with 5xx failures.
