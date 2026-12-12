# sfnt

<!-- readmeter:views -->
![README](https://github.com/LIghtJUNction/gh-readmeter/releases/download/portfolio-readmeters/repo-1485775936.gif)![README views (estimated)](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.github.com%2Frepos%2FLIghtJUNction%2Fgh-readmeter%2Freleases%2Fassets%2F872169521&query=%24.download_count&label=README%20%E6%9F%A5%E7%9C%8B%E6%AC%A1%E6%95%B0%EF%BC%88%E4%BC%B0%E7%AE%97%EF%BC%89&style=flat-square&labelColor=24292f&color=087f70)
<!-- /readmeter:views -->

An OpenType font reader and rasterizer written in x86-64 assembly for Linux.
It reads TrueType outlines, TTC collections and CFF/Type2, and renders grayscale
glyphs and supported COLR v0/CPAL, CBDT/CBLC and sbix color glyphs.
PNG-backed bitmap glyphs use the static [imagecodecs](https://github.com/asmrsh/imagecodecs) library.
The production library links no runtime libraries.

## Build and use

```sh
asmr sync
asmr build --release --no-check
asmr test --no-check
```

Add `sfnt = "0.1.3"` to `[dependencies]` in `asmr.toml`, run `asmr sync`,
and include `sfnt/font.inc`. Link `libsfnt.a` and `libimagecodecs.a`.
The header defines the SysV x86-64 register contracts and bitmap layout.
The existing `font_` symbols are retained so assembly consumers can use the
reader without a terminal or graphical frontend.

`font_open` owns a snapshot of the font file. A successful open remains safe
after the source file is changed or truncated. `font_raster` returns a cached
bitmap descriptor that remains valid until the next raster or close operation.
Call the library serially: the implementation shares bounded scratch storage.
Files are limited to 128 MiB, faces to 64, outline points to 32,768, contours
to 4,096 and edges to 65,536. Grayscale and color bitmap caches are bounded to
16 MiB and 8 MiB respectively. Closing the last face releases both cache
mappings; opening another face allocates them again when a raster needs them.
Unsupported or malformed inputs return a negative errno where documented.

## Snapshot memory

Fonts below 1 MiB keep the direct anonymous snapshot path. Copying these small
files avoids the filesystem and page-fault overhead of creating a lazy clone.
For larger fonts, the reader first attempts an unnamed copy-on-write snapshot
in `/var/tmp`. The source and temporary inode must be on a filesystem that
supports reflink cloning. Font data is paged in as needed instead of prefaulting the complete file.
The clone's descriptor is closed after mapping, and no cache file is left in
the directory.

`font_open_mapped` explicitly attempts the same immutable file-backed snapshot
for fonts of every size. It retains the anonymous-copy fallback and the same
snapshot lifetime; it never maps the mutable source directly. This opt-in can
reduce resident snapshot pages, at the cost of filesystem work and first-use
page faults. `font_open` keeps its existing 1 MiB threshold.

If cloning is unavailable, the reader uses the original bounded anonymous
snapshot. The selected path does not change the public ABI, font formats or
snapshot lifetime. The clone's length is checked before mapping to reject a
source that changed size during the open. Font accesses are marked random so
large, mostly unused tables do not trigger sequential read-ahead.

## Releasing idle scratch pages

`font_trim_scratch()` returns zero after a best-effort attempt to release
complete pages of expired outline workspace. Call it only between serialized
font operations. It preserves open faces, cached bitmap descriptors and pixels,
and all cache and format limits. Shared boundary pages remain allocated.
A failed release does not change rendering behavior; the next raster rebuilds
any scratch pages it needs. That first call can incur additional page faults,
so callers should choose an idle boundary instead of trimming every frame.

## Verification

`tests/test_font.py` generates a small TrueType font and checks the public
open, lookup, metrics and raster APIs, invalid input rejection, and snapshot
ownership after a source file is truncated. It also checks independent TTC
faces, lazy clone residency where the filesystem supports it, and release
and reuse of both bitmap caches after the last face closes. Repeated idle
trims preserve cached descriptor and pixel bytes after source truncation; a
subsequent cache miss must still rasterize successfully. Python, FontTools
and a C linker are test tools; they are absent from the production dependency graph.
The ztty consumer retains its CFF, color-font and shaping integration tests.

`tools/benchmark_font.py` builds an unchanged committed baseline and current
sources, then compares real Latin, CJK and emoji fonts in alternating rounds:

```sh
python3 tools/benchmark_font.py --baseline-ref v0.1.0 --rounds 5 \
  --output artifacts/font-performance.json
```

The benchmark pins one CPU and checks exact glyph metrics and bitmap bytes
before reporting timings. It records font open, first lookup, first raster,
their combined latency, and repeated lookup/raster work separately. Source
font pages are warmed while hashing the input; each clone still has a new
inode. Results therefore describe that measured workload and cache state.
See the [0.1.1 measurement](docs/memory-and-performance.md) for the recorded
conditions, medians and raw samples.

Extracted from [ztty at `bbd2140bf670`](https://github.com/LIghtJUNction/ztty/tree/bbd2140bf670710344e0997c6e4b36cd64307636).
The initial release preserves the implementation and ABI. Moving it into a
static library changes source ownership, without adding a runtime service.
`--no-check` skips ASFF analysis of the existing internal register contracts;
assembly and behavioral tests still run. MIT license.
