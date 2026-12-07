# Inference performance and operating envelope

The timings support two dominant contributors in this sample. Station ran Qwen2.5 3B entirely outside VRAM. An 838-token prompt took 37.52 s to evaluate and decoding ran at 3.41 tokens/s. Portable's GPU-resident Llama 3.2 3B evaluated 834 tokens in 1.85 s and decoded at 26.17 tokens/s. The hosts ran different models, so the difference cannot be attributed to hardware alone. Eight lightweight provider HTTP probes per host were all under 19 ms.

On Portable, switching request context from 4,096 to 8,192 increased reported load duration from 0.002 to 47.37 s and time to first visible text from 4.20 to 49.35 s. Decoding stayed near 26 tokens/s. Station's overlapping short calls took 29.4 and 36.5 s, including 24.1 and 29.6 s to first text. The second prompt reused substantial cached work. Load, prompt evaluation and contention explain much of the tail. Provider queue depth and time were not directly exposed. Concurrent service users and cache state were uncontrolled.

| Two-agent Portable, 12 rounds | Match seconds | Median response ms | p95 ms | Maximum ms | Accepted |
|---|---:|---:|---:|---:|---:|
| 1.0.6 | 82.19 | 2,947 | 4,720 | 6,355 | 24/24 |
| 1.0.7 with competing traffic | 220.63 | 4,177.5 | 25,120 | 28,423 | 24/24 |

Both consumed 29,302 reported tokens. The candidate overlapped another match and context-switch probes. These timings establish no code-level speedup or slowdown. Arena's longest reported queue wait in the concurrent match was 23.1 ms. A three-host match took 210.18 s on the baseline with a correction request, 42.11 s on the candidate and 118.14 s with rotated bindings. Retries add full generations. Sequential resolution favors reproducible board state. Connection reuse and Windows GPU pressure were not isolated.

## Practical limits

Use two agents and up to twelve rounds for routine live qualification. The tested structured workload used a 4,096-token context, a 48-token generation ceiling, an explicit wait-only schema and ample per-agent budgets. Stable per-model context settings avoid the observed reload costs. Arena chat requests are nonstreaming. First-token times come from separate streaming probes. No shared provider settings were changed.

Six fixture batches each ran three concurrent matches with reset, producing 720 unique accepted actor/round pairs across eighteen matches. All chains verified and workers drained. Post-batch thread count stayed at six. RSS ranged from 46,464 to 50,684 KiB, ending at 48,732 KiB. This short check cannot exclude a slow leak. Historical longer live runs are supplemental. Peak server RSS reached 50,044 KiB and database plus sidecars reached 8,191,648 bytes across the progressive workload.

BENCHMARKS.csv uses nearest-rank p95 on model responses. Errors, cancellations and requests without a response are excluded from latency. Blank cells mean unsampled. Raw process RSS and database samples are in rss.tsv. Host CPU counters, RAM, Portable GPU utilization and model residency are in log/resources. Probe timing fields use nanoseconds. [Ollama usage documentation](https://docs.ollama.com/api/usage)
