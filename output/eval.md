# Drafting evaluation

- Drafter: **offline keywords**
- Samples: 30, runs: 3
- Generated: 2026-12-06 04:59

## Match with the staff member's labels (per run)

| Run | Tag precision | Tag recall | Tag F1 | Exact tag set | needs_review accuracy | needs_review precision | needs_review recall | Model fallbacks |
|---|---|---|---|---|---|---|---|---|
| 1 | 97.7% | 100.0% | 98.8% | 96.7% | 100.0% | 100.0% | 100.0% | 0 |
| 2 | 97.7% | 100.0% | 98.8% | 96.7% | 100.0% | 100.0% | 100.0% | 0 |
| 3 | 97.7% | 100.0% | 98.8% | 96.7% | 100.0% | 100.0% | 100.0% | 0 |

needs_review in run 1: 4 correctly flagged, 0 flagged but not needed, 0 needed but missed.

## Cases that go wrong (run 1)

| Sample | Problem | Experience (shortened) |
|---|---|---|
| S12 | extra tags: repair | I repair old radios as a hobby. I worked in a fabrication shop years a |

## Change between runs

- Samples whose tags differ between runs: 0 of 30
- Samples whose needs_review differs between runs: 0 of 30
- Tag F1 across runs: min 98.8%, max 98.8%, spread 0.0%
- Unstable samples: none

## Time per draft

- Drafts timed: 90
- Mean 0.12 ms, median 0.10 ms, p95 0.16 ms, max 1.37 ms
