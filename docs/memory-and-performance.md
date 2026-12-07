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

## Version 0.1.4: live state and feature sections

Complete CFF, variation, and bitmap routines now have separate text sections. A consumer can keep these routines outside its common path without removing format support. Common wrappers remain available, and the ztty integration checks real linked page boundaries rather than inferring resident memory from source size.

The live-data change places raster controls, all 17 transform matrices and the start of the grayscale descriptor cache together. The 64 face records remain contiguous and start at a page boundary. All 2,048 grayscale descriptors, 1,024 color descriptors and bitmap capacities remain available. `font_trim_scratch` starts at the outline point array; it leaves matrices and every live cache descriptor intact. The reserved BSS grows by 4,096 bytes to preserve subsequent objects' offsets within pages. Reserved address space is distinct from physical pages written by a running process.

[The native tests](../tests/test_font.py) cover the last grayscale descriptor, all 64 face slots, the seventeenth matrix, the first and last scratch bytes, and a real failed discard on locked memory. All 14 tests passed on the development host. Separate before/after probes compared 864 complete bitmap results across TrueType, CFF, COLR, SBIX, CBDT and variation fixtures with identical output. The full terminal link verified load permissions, NX stack, and unchanged unrelated BSS page offsets.

These changes do not establish a universal latency improvement. First use of an immutable mapped font can still require file reads. Application-level memory and latency must include the final process tree and visible output, as in ztty's fixed 80 by 24 benchmark.

## Version 0.1.5: bounded glyph page hints

`font_hint_glyph(face, glyph, pixels, style, foreground, max_pages)` issues best-effort page advice for a final shaped glyph. The [implementation](../src/font.s) checks the glyph record's byte range against the face's owned immutable snapshot and accepts its entire enclosing page range only when it fits `max_pages` 4,096-byte pages. It returns the page count when advice succeeds. A matching existing raster-cache entry, unsupported or invalid input, an empty or over-budget range, or advice failure returns zero.

The call may change shared locator scratch, so it must run between serialized font operations. It does not open source files, allocate bitmap storage, publish cache entries, or change open faces, cached descriptors or pixel bytes. Existing APIs and all face, cache and format capacities remain available; the [public header](../include/sfnt/font.inc) documents the new call.

The supported hints cover a TrueType glyph record, the top-level charstring of an already prepared CFF face, or a selected CBDT/sbix bitmap record including its header. Composite component records, CFF subroutines, sbix dupe targets and COLR layer graphs remain with the normal renderer. The [bitmap locators](../include/sfnt/font_bitmap.inc) are shared with that renderer, so locating a record does not require decoding its image first.

The complete new function lives in `.text.font.hint`. Consumers that enumerate feature sections explicitly must include this section when linking the API. It remains a regular static-library symbol.

All 18 [native font tests](../tests/test_font.py) passed on the development host. The new cases cover bounded and zero budgets, invalid inputs, source truncation, cached results, prepared CFF state, bitmap records and COLR fallback. They check that face records and cached descriptor/pixel bytes are preserved.

The earlier timing table still describes 0.1.1. Span lookup can itself fault on metadata, and accepted advice does not guarantee that pages are resident when rasterization begins. Assess this optional call using both latency observed by the caller and resident memory under the actual workload.
