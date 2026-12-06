# Font memory and performance

This measurement compares the unmodified `v0.1.0` source commit with the 0.1.1 snapshot, cache-lifetime and lookup changes. Each sample uses a fresh process and checks exact glyph metrics and bitmap bytes. The production library remains assembly-only.

## Measurement conditions

- Linux x86-64 on an Intel Core i9-12900HX; nine alternating baseline/current rounds pinned to CPU 0.
- Font source pages are warm after input hashing. Each copy-on-write snapshot creates a new unnamed inode.
- Latin: DejaVuSansMono.ttf, 343,140 bytes; CJK: NotoSansCJK-Regular.ttc, 19,484,784 bytes; emoji: NotoColorEmoji.ttf, 10,730,124 bytes.
- Lookup and raster batches run inside a native test driver. Their timings exclude Python, process startup and dynamic-library loading.

## Observed medians

| Workload | Open to first bitmap, old / new (ms) | Lookup, old / new (ns/call) | Uncached raster, old / new (us/call) | Cached raster, old / new (ns/call) |
|---|---:|---:|---:|---:|
| latin | 0.172 / 0.158 | 15.866 / 7.351 | 6.017 / 6.166 | 8.480 / 8.743 |
| cjk | 9.038 / 1.995 | 27.282 / 12.484 | 10.345 / 10.752 | 6.809 / 6.924 |
| emoji | 5.158 / 1.014 | 15.487 / 7.176 | 252.482 / 253.547 | 5.656 / 5.345 |

Large-font open-to-first-bitmap latency and repeated lookup improve in this run. The smaller raster differences are reported separately: uncached medians vary by about +0.4% to +3.9%, and cached medians by about -5.5% to +3.1%. These measurements do not establish a universal zero-regression guarantee.

A lazy clone defers some reads from `font_open` to the first lookup or raster. Use the combined open-to-first-bitmap timing when assessing initial display latency; the individual first-call timings and all nine samples remain in the [raw report](benchmarks/font-0.1.1.json).

The regression suite separately checks source truncation, TTC face ownership, demand residency for an 8 MiB fixture on a reflink-capable filesystem, and release of both bitmap mappings after the last face closes. Ztty measures the resulting terminal process-tree memory with its own workload and viewport.

## Reproduce

```sh
python3 tools/benchmark_font.py --baseline-ref v0.1.0 --rounds 9 \
  --output artifacts/font-performance.json
```

The raw report records source and font hashes, compiler version, CPU affinity, exact-output checks and timing ranges. Filesystems without the clone support use the bounded anonymous snapshot path, so their memory and startup results can differ.
