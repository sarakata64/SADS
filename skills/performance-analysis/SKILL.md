---
name: performance-analysis
description: Measure, locate, then optimise.
---

# performance-analysis

1. Define the metric (latency p95, throughput, memory, startup) and a reproducible benchmark.
2. Profile to find where time or memory goes; check query plans and N+1 patterns.
3. Change one thing at a time and re-measure; keep the benchmark.
4. Report before/after numbers with the environment. Do not trade correctness for speed.
