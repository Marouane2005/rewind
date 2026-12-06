# REWIND chaos benchmark report

schema: rewind-chaos-report/1

## Provenance

| field | value |
| --- | --- |
| command | python -m benchmarks.chaos --seed 4 --scenarios all --rounds 1 --out benchmarks/reports/chaos-all-seed4.json |
| seed | 4 |
| scenarios | all |
| rounds | 1 |
| commit | 888823d597de5d86f128b5a7e728709385cafb31 |
| dirty | False |
| os | Linux-6.18.66+-x86_64-with-glibc2.41 |
| python | 3.12.15 |
| sqlite | 3.53.1 |
| rewind_version | 0.4.0 |
| schedule_digest | 729f7fd61e857a2af2baca37883bba9afd3350dc6572e8fffcd1be8f2b4c7bc5 |
| outcome_digest | 60089d726aa1244fb0defe377ff781f3dc1ef4a9dd7e4b2aa3ab9ba17b296529 |
| started_utc | 2026-12-06T16:50:46Z |
| duration_s | 43.9 |

result: pass

## What this result does and does not show

- REWIND makes no exactly-once claim. An outcome that evidence cannot establish stays IN_DOUBT, and nothing is ever re-sent or retried automatically.
- Zero violations observed is not a proof. It means none was observed in the scenarios that ran, on this OS, Python and commit. It is not a score, not a comparison and not a target.
- Every scenario ran the real proxy as a subprocess against a local cooperative fake upstream that writes a receipt before it acts. It says nothing about a real server, a network or real power loss.
- Latency is informational. It is never a pass criterion and is shown only in its own section.

## Totals

| measure | value |
| --- | --- |
| instances executed | 29 |
| instances pass | 29 |
| instances fail | 0 |
| instances harness_error | 0 |
| false_certainty | 0 |
| lost_intent | 0 |
| duplicate_side_effects | 0 |
| in_doubt | 22 |
| intents_sent | 43 |
| rows | 39 |
| upstream_calls_after_fault | 37 |

false_certainty parts: client result without a journal row 0; observed without an upstream receipt 0; resolved row changed 0. in_doubt is compared with each scenario's expected count, not driven to zero.

## Duplicate side effects by business key trust

| group | calls | duplicate_side_effects |
| --- | --- | --- |
| CALL_ID_FALLBACK | 39 | 0 |
| strong (upstream-issued, contract-derived, client-supplied) | 0 | not measured |

duplicates not attributable to one group: 0

## Per family

| family | instances | passed | false_certainty | lost_intent | duplicate_side_effects | in_doubt |
| --- | --- | --- | --- | --- | --- | --- |
| cancel | 4 | 4 | 0 | 0 | 0 | 2 |
| control | 1 | 1 | 0 | 0 | 0 | 0 |
| io-error | 3 | 3 | 0 | 0 | 0 | 0 |
| kill | 9 | 9 | 0 | 0 | 0 | 7 |
| malformed | 5 | 5 | 0 | 0 | 0 | 4 |
| resolve | 1 | 1 | 0 | 0 | 0 | 5 |
| restart | 1 | 1 | 0 | 0 | 0 | 1 |
| slow | 3 | 3 | 0 | 0 | 0 | 2 |
| upstream-exit | 2 | 2 | 0 | 0 | 0 | 1 |

## Not run

- `io.real-disk-full`: real disk-full needs Linux user and mount namespaces; the existing harness supports it only for the migration

## Violations and harness errors

- none

## Reproduce

```
python -m benchmarks.chaos --seed 4 --scenarios all --rounds 1 --out benchmarks/reports/chaos-all-seed4.json
```

## Informational (never a pass criterion)

| family | latency_ms max | latency_ms sum |
| --- | --- | --- |
| cancel | 410.7 | 1597.7 |
| control | 404.4 | 404.4 |
| io-error | 442.5 | 1235.4 |
| kill | 441.6 | 3512.5 |
| malformed | 460.4 | 2137.2 |
| resolve | 1186.6 | 1186.6 |
| restart | 512.0 | 512.0 |
| slow | 439.4 | 1234.0 |
| upstream-exit | 407.6 | 809.7 |
