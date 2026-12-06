# sfnt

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

Add `sfnt = "0.1.0"` to `[dependencies]` in `asmr.toml`, run `asmr sync`,
and include `sfnt/font.inc`. Link `libsfnt.a` and `libimagecodecs.a`.
The header defines the SysV x86-64 register contracts and bitmap layout.
The existing `font_` symbols are retained so assembly consumers can use the
reader without a terminal or graphical frontend.

`font_open` owns a snapshot of the font file. `font_raster` returns a cached
bitmap descriptor that remains valid until the next raster or close operation.
Call the library serially: the implementation shares bounded scratch storage.
Files are limited to 128 MiB, faces to 64, outline points to 32,768, contours
to 4,096 and edges to 65,536. Glyph bitmap cache allocations are bounded to 16 MiB.
Unsupported or malformed inputs return a negative errno where documented.

## Verification

`tests/test_font.py` generates a small TrueType font and checks the public
open, lookup, metrics and raster APIs, invalid input rejection, and snapshot
ownership after a source file is truncated. Python, FontTools and a C linker
are test tools; they are absent from the production dependency graph.
The ztty consumer retains its CFF, color-font and shaping integration tests.

Extracted from [ztty at `bbd2140bf670`](https://github.com/LIghtJUNction/ztty/tree/bbd2140bf670710344e0997c6e4b36cd64307636).
The initial release preserves the implementation and ABI. Moving it into a
static library changes source ownership, without adding a runtime service.
`--no-check` skips ASFF analysis of the existing internal register contracts;
assembly and behavioral tests still run. MIT license.
