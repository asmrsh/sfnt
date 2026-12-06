#!/usr/bin/env python3
"""Compare a committed sfnt snapshot with current sources on real system fonts.

Run in the sfnt checkout, or pass --repo. This creates temporary build products,
never changes the checkout, and never modifies a source font. The baseline is
built from unmodified Git objects, including its original snapshot semantics.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import statistics
import struct
import subprocess
import tempfile


DRIVER = r'''
#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    unsigned char *data;
    uint32_t width, height, stride;
    int32_t left, top, advance;
    uint32_t format, reserved;
} Bitmap;
_Static_assert(sizeof(Bitmap) == 40, "sfnt Bitmap ABI");
typedef intptr_t (*Open)(const char *, unsigned);
typedef void (*Close)(void *);
typedef unsigned (*Glyph)(void *, unsigned);
typedef intptr_t (*Metrics)(void *, unsigned, int32_t *);
typedef intptr_t (*Raster)(void *, unsigned, unsigned, unsigned, unsigned);

static uint64_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) { perror("clock_gettime"); exit(2); }
    return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}
static void *symbol(void *handle, const char *name) {
    void *p = dlsym(handle, name);
    if (!p) { fprintf(stderr, "%s: %s\n", name, dlerror()); exit(2); }
    return p;
}
static uint64_t value(const Bitmap *b) {
    return (uint64_t)b->width * 131 + (uint64_t)b->height * 17 +
           (uint32_t)b->advance + (uint64_t)b->format * 65537;
}
/* Capture exact descriptor fields and pixels outside every timed region. */
static void capture(FILE *out, unsigned cp, unsigned gid, unsigned px, const Bitmap *b) {
    uint64_t bytes = (uint64_t)b->stride * b->height;
    uint64_t row_bytes = (uint64_t)b->width * (b->format ? 4 : 1);
    if (b->format > 1 || row_bytes > b->stride || bytes > 134217728ULL ||
        (bytes && !b->data)) { fprintf(stderr, "invalid bitmap descriptor\n"); exit(2); }
    uint32_t header[] = {cp, gid, px, b->width, b->height, b->stride,
        (uint32_t)b->left, (uint32_t)b->top, (uint32_t)b->advance, b->format, b->reserved};
    if (fwrite(header, sizeof(header), 1, out) != 1 ||
        fwrite(&bytes, sizeof(bytes), 1, out) != 1 ||
        (bytes && fwrite(b->data, 1, (size_t)bytes, out) != bytes)) {
        perror("write bitmap capture"); exit(2);
    }
}

int main(int argc, char **argv) {
    if (argc != 10) { fprintf(stderr, "driver: expected 9 arguments\n"); return 2; }
    unsigned index = (unsigned)strtoul(argv[3], NULL, 10);
    unsigned px = (unsigned)strtoul(argv[4], NULL, 10);
    unsigned lookup_cycles = (unsigned)strtoul(argv[6], NULL, 10);
    unsigned raster_cycles = (unsigned)strtoul(argv[7], NULL, 10);
    unsigned sizes = (unsigned)strtoul(argv[8], NULL, 10);
    unsigned cps[128], gids[128], formats[128], count = 0;
    char *list = strdup(argv[5]);
    if (!list) { perror("strdup"); return 2; }
    for (char *s = strtok(list, ","); s; s = strtok(NULL, ",")) {
        char *end; unsigned long cp = strtoul(s, &end, 16);
        if (*end || cp > 0x10ffff || count == 128) return 2;
        cps[count++] = (unsigned)cp;
    }
    free(list);
    if (!count) return 2;
    void *handle = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!handle) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 2; }
    Open open_font = (Open)symbol(handle, "font_open");
    Close close_font = (Close)symbol(handle, "font_close");
    Glyph glyph = (Glyph)symbol(handle, "font_glyph");
    Metrics metrics = (Metrics)symbol(handle, "font_metrics");
    Raster raster = (Raster)symbol(handle, "font_raster_color");
    FILE *out = fopen(argv[9], "wb");
    if (!out) { perror("open bitmap capture"); return 2; }
    void *face = NULL;
    const char *stage = "font_open";
    intptr_t result = 0;
    (void)now(); /* Resolve/warm the clock path before the first timed call. */
    uint64_t t0 = now();
    result = open_font(argv[2], index);
    uint64_t t1 = now();
    if (result <= 0) goto unsupported;
    face = (void *)result;
    stage = "first_lookup";
    gids[0] = glyph(face, cps[0]);
    uint64_t t2 = now();
    if (!gids[0]) { result = 0; goto unsupported; }
    stage = "first_raster";
    result = raster(face, gids[0], px, 0, 0xffffff);
    uint64_t t3 = now();
    if (result <= 0) goto unsupported;
    Bitmap *bitmap = (Bitmap *)result;
    formats[0] = bitmap->format;
    capture(out, cps[0], gids[0], px, bitmap);
    int32_t met[4] = {0};
    intptr_t metrics_status = metrics(face, px, met);
    for (unsigned i = 1; i < count; ++i) {
        stage = "lookup";
        gids[i] = glyph(face, cps[i]);
        if (!gids[i]) { result = 0; goto unsupported; }
        stage = "raster";
        result = raster(face, gids[i], px, 0, 0xffffff);
        if (result <= 0) goto unsupported;
        bitmap = (Bitmap *)result;
        formats[i] = bitmap->format;
        capture(out, cps[i], gids[i], px, bitmap);
    }
    uint64_t uncached_sum = 0, lookup_sum = 0, raster_sum = 0;
    uint64_t begin = now();
    for (unsigned size = 1; size <= sizes; ++size) {
        for (unsigned i = 0; i < count; ++i) {
            result = raster(face, gids[i], px + size, 0, 0xffffff);
            if (result <= 0) { stage = "uncached_raster"; goto unsupported; }
            uncached_sum += value((Bitmap *)result);
        }
    }
    uint64_t uncached_ns = now() - begin;
    /* At most 17*9 entries: all remain below the existing cache capacity. */
    for (unsigned size = 1; size <= sizes; ++size) {
        for (unsigned i = 0; i < count; ++i) {
            result = raster(face, gids[i], px + size, 0, 0xffffff);
            if (result <= 0) { stage = "capture_raster"; goto unsupported; }
            capture(out, cps[i], gids[i], px + size, (Bitmap *)result);
        }
    }
    begin = now();
    for (unsigned cycle = 0; cycle < lookup_cycles; ++cycle)
        for (unsigned i = 0; i < count; ++i) lookup_sum += glyph(face, cps[i]);
    uint64_t lookup_ns = now() - begin;
    begin = now();
    for (unsigned cycle = 0; cycle < raster_cycles; ++cycle) {
        for (unsigned i = 0; i < count; ++i) {
            result = raster(face, gids[i], px, 0, 0xffffff);
            if (result <= 0) { stage = "cached_raster"; goto unsupported; }
            raster_sum += value((Bitmap *)result);
        }
    }
    uint64_t raster_ns = now() - begin;
    close_font(face);
    if (fclose(out)) { perror("close bitmap capture"); return 2; }
    printf("{\"status\":\"ok\",\"timing_ns\":{\"font_open\":%" PRIu64
           ",\"first_lookup\":%" PRIu64 ",\"first_raster\":%" PRIu64
           ",\"open_to_first_bitmap\":%" PRIu64 ",\"uncached_raster_total\":%" PRIu64
           ",\"lookup_total\":%" PRIu64 ",\"cached_raster_total\":%" PRIu64 "},",
           t1-t0, t2-t1, t3-t2, t3-t0, uncached_ns, lookup_ns, raster_ns);
    printf("\"calls\":{\"uncached_raster\":%u,\"lookup\":%" PRIu64
           ",\"cached_raster\":%" PRIu64 "},\"correctness\":{\"metrics_status\":%" PRIdPTR
           ",\"metrics\":[%d,%d,%d,%d],\"lookup_sum\":%" PRIu64
           ",\"cached_raster_sum\":%" PRIu64 ",\"uncached_raster_sum\":%" PRIu64 ",\"glyph_ids\":[",
           sizes*count, (uint64_t)lookup_cycles*count, (uint64_t)raster_cycles*count,
           metrics_status, met[0], met[1], met[2], met[3], lookup_sum, raster_sum, uncached_sum);
    for (unsigned i=0; i<count; ++i) printf("%s%u", i ? "," : "", gids[i]);
    printf("],\"formats\":[");
    for (unsigned i=0; i<count; ++i) printf("%s%u", i ? "," : "", formats[i]);
    printf("]}}\n");
    dlclose(handle);
    return 0;
unsupported:
    if (face) close_font(face);
    fclose(out);
    printf("{\"status\":\"unsupported\",\"stage\":\"%s\",\"result\":%" PRIdPTR "}\n", stage, result);
    dlclose(handle);
    return 0;
}
'''

CASES = {
    "latin": ("AMWm0123456789@fi", "monospace", [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
        "/usr/share/fonts/ttf-dejavu/DejaVuSansMono.ttf"]),
    "cjk": ("中文终端内存测试日本語", "monospace:lang=zh-cn", [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto/NotoSansCJK-Regular.ttc"]),
    "emoji": ("😀🚀🌍🎉", "emoji", [
        "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
        "/usr/share/fonts/noto/NotoColorEmoji.ttf",
        "/usr/share/fonts/google-noto-emoji-fonts/NotoColorEmoji.ttf"]),
}


def command(argv, **kwargs):
    return subprocess.run(list(map(str, argv)), check=True, capture_output=True, **kwargs)


def file_identity(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def export_sources(repo, destination, revision=None):
    if revision:
        paths = command(["git", "-C", repo, "ls-tree", "-r", "--name-only", revision,
                         "--", "src/font.s", "include"]).stdout.decode().splitlines()
    else:
        paths = ["src/font.s"] + [str(path.relative_to(repo)) for path in sorted((repo / "include").rglob("*.inc"))]
    identities = {}
    for relative in paths:
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            raise RuntimeError(f"invalid source path: {relative}")
        content = (command(["git", "-C", repo, "show", f"{revision}:{relative}"]).stdout
                   if revision else (repo / path).read_bytes())
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        identities[relative] = hashlib.sha256(content).hexdigest()
    return identities


def font_choice(explicit, candidates, query):
    if explicit:
        return explicit.resolve()
    for candidate in candidates:
        if Path(candidate).is_file():
            return Path(candidate)
    if shutil.which("fc-match"):
        match = command(["fc-match", "-f", "%{file}\n", query]).stdout.decode().splitlines()
        if match and Path(match[0]).is_file():
            return Path(match[0]).resolve()
    return None


def table_tags(path, index):
    with path.open("rb") as font:
        header = font.read(12)
        if len(header) != 12:
            raise RuntimeError(f"short font: {path}")
        if header[:4] == b"ttcf":
            count = struct.unpack_from(">I", header, 8)[0]
            if index >= count:
                raise RuntimeError(f"TTC index {index} outside {count} faces: {path}")
            font.seek(12 + index * 4)
            offset = struct.unpack(">I", font.read(4))[0]
            font.seek(offset)
            header = font.read(12)
        elif index:
            raise RuntimeError(f"non-TTC font with index {index}: {path}")
        count = struct.unpack_from(">H", header, 4)[0]
        if count > 1024:
            raise RuntimeError(f"invalid table count: {path}")
        directory = font.read(count * 16)
        if len(directory) != count * 16:
            raise RuntimeError(f"truncated table directory: {path}")
        return [directory[i:i+4].decode("ascii", errors="replace") for i in range(0, len(directory), 16)]


def summary(samples):
    keys = samples["baseline"][0]["timing_ns"]
    result = {}
    for key in keys:
        values = {name: [sample["timing_ns"][key] for sample in rows] for name, rows in samples.items()}
        medians = {name: statistics.median(rows) for name, rows in values.items()}
        result[key] = {"median_ns": medians,
                       "range_ns": {name: [min(rows), max(rows)] for name, rows in values.items()},
                       "current_over_baseline": medians["current"] / medians["baseline"],
                       "paired_ratio_median": statistics.median(c / b for b, c in zip(values["baseline"], values["current"]))}
    for metric in ("lookup", "cached_raster", "uncached_raster"):
        key = metric + "_total"
        result[key]["median_ns_per_call"] = {
            name: statistics.median(sample["timing_ns"][key] / sample["calls"][metric] for sample in rows)
            for name, rows in samples.items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--baseline-ref", default="HEAD")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--pixels", type=int, default=20)
    parser.add_argument("--uncached-sizes", type=int, default=8)
    parser.add_argument("--lookup-cycles", type=int, default=100000)
    parser.add_argument("--raster-cycles", type=int, default=100000)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--output", type=Path, default=Path("artifacts/font-performance.json"))
    for name in CASES:
        parser.add_argument(f"--{name}-font", type=Path)
        parser.add_argument(f"--{name}-index", type=int, default=0)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 21 or not 1 <= args.uncached_sizes <= 8:
        parser.error("rounds must be 1..21 and uncached-sizes 1..8")
    if not 4 <= args.pixels <= 256 - args.uncached_sizes:
        parser.error("pixels and size sweep must fit sfnt's 4..256 range")
    if any(not 1 <= value <= 10000000 for value in (args.lookup_cycles, args.raster_cycles)):
        parser.error("lookup/raster cycles must be 1..10000000")
    if any(getattr(args, f"{name}_index") < 0 for name in CASES):
        parser.error("font indices must be nonnegative")
    allowed = os.sched_getaffinity(0)
    cpu = min(allowed) if args.cpu is None else args.cpu
    if cpu not in allowed:
        parser.error(f"CPU {cpu} is outside the allowed affinity")
    os.sched_setaffinity(0, {cpu})
    repo = args.repo.resolve()
    revision = command(["git", "-C", repo, "rev-parse", "--verify", f"{args.baseline_ref}^{{commit}}"] ).stdout.decode().strip()
    codec = repo / ".asmr/lib/libimagecodecs.a"
    if not codec.is_file():
        parser.error(f"missing {codec}; sync existing sfnt dependencies first")
    compiler = shlex.split(os.environ.get("CC", "cc"))
    report = {"schema": 1, "status": "running", "baseline_commit": revision,
              "cpu_affinity": [cpu], "rounds": args.rounds,
              "compiler": command([*compiler, "--version"]).stdout.decode().splitlines()[0],
              "codec": file_identity(codec), "sources": {}, "libraries": {}, "fonts": {}, "cases": {},
              "method": {"first_use": "Fresh child process and fresh dlopen state; timings inside native driver exclude process startup and dlopen.",
                         "source_cache": "Full font SHA-256 is read before samples; warm source page cache, no drop_caches. Each cloned inode is still new.",
                         "first_bitmap": "font_open + first font_glyph + first font_raster_color; font_metrics follows, outside first-use timing.",
                         "steady": "Native C loops, identical function-pointer overhead; lookup and cached raster batches. Distinct larger sizes measure uncached raster calls.",
                         "correctness": "Exact captured descriptor/pixel byte equality plus metrics, glyph IDs and batch result sums; no pointer addresses are compared.",
                         "order": "Alternating baseline/current order each round; every native driver inherits the selected CPU affinity."}}
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")

    with tempfile.TemporaryDirectory(prefix="sfnt-font-benchmark-") as directory:
        work = Path(directory)
        driver_source = work / "driver.c"
        driver_source.write_text(DRIVER)
        driver = work / "driver"
        command([*compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", driver_source, "-ldl", "-o", driver])
        libraries = {}
        for name, ref in (("baseline", revision), ("current", None)):
            tree = work / name
            report["sources"][name] = export_sources(repo, tree, ref)
            library = tree / "font.so"
            command([*compiler, "-shared", "-fPIC", "-Wl,-Bsymbolic", "-Wa,-I" + str(tree / "include"),
                     tree / "src/font.s", codec, "-o", library])
            libraries[name] = library
            report["libraries"][name] = file_identity(library)
        save()
        for name, (text, query, candidates) in CASES.items():
            path = font_choice(getattr(args, f"{name}_font"), candidates, query)
            if path is None or not path.is_file():
                report["cases"][name] = {"status": "missing_font", "hint": f"pass --{name}-font PATH"}
                save()
                print("FONT", name, "missing: pass an explicit font path", flush=True)
                continue
            index = getattr(args, f"{name}_index")
            report["fonts"][name] = {**file_identity(path), "index": index, "tables": table_tags(path, index),
                                      "codepoints": [f"U+{ord(c):04X}" for c in text], "pixels": args.pixels}
            samples = {variant: [] for variant in libraries}
            expected = expected_pixels = None
            for number in range(args.rounds):
                order = list(libraries) if number % 2 == 0 else list(reversed(libraries))
                for variant in order:
                    capture = work / "pixels.bin"
                    run = command([driver, libraries[variant], path, index, args.pixels,
                                   ",".join(f"{ord(c):x}" for c in text), args.lookup_cycles,
                                   args.raster_cycles, args.uncached_sizes, capture], timeout=120)
                    sample = json.loads(run.stdout)
                    pixels = capture.read_bytes()
                    signature = sample.get("correctness", sample)
                    if expected is None:
                        expected, expected_pixels = signature, pixels
                    if signature != expected or pixels != expected_pixels:
                        raise AssertionError(f"font metrics/bitmap/lookup changed: {name}, {variant}, round {number+1}")
                    if sample["status"] == "ok":
                        if sample["correctness"]["lookup_sum"] != args.lookup_cycles * sum(sample["correctness"]["glyph_ids"]):
                            raise AssertionError("lookup batch did not produce all expected glyph IDs")
                    sample["round"] = number + 1
                    sample["pixel_capture_sha256"] = hashlib.sha256(pixels).hexdigest()
                    sample["pixel_capture_bytes"] = len(pixels)
                    samples[variant].append(sample)
                if samples["baseline"][-1]["status"] != "ok":
                    break
            case = {"status": samples["baseline"][0]["status"], "samples": samples}
            if case["status"] == "ok":
                tags = set(report["fonts"][name]["tables"])
                formats = set(expected["formats"])
                if formats == {1} and ({"CBDT", "CBLC"} <= tags or "sbix" in tags):
                    route = "embedded_color_bitmap"
                elif 1 in formats:
                    route = "color_vector_or_mixed; not confirmed embedded bitmap"
                else:
                    route = "A8_outline; this case does not exercise color bitmap decoding"
                case.update(raster_route=route, summary=summary(samples))
                print("FONT", name, route, json.dumps({key: value["current_over_baseline"] for key, value in case["summary"].items()}), flush=True)
            else:
                print("FONT", name, "unsupported", samples["baseline"][0], flush=True)
            report["cases"][name] = case
            save()
        report["status"] = "complete"
        save()
    print("REPORT", output)
    return 0 if all(case["status"] == "ok" for name, case in report["cases"].items() if name != "emoji") else 1


if __name__ == "__main__":
    raise SystemExit(main())

