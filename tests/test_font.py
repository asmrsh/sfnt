#!/usr/bin/env python3
"""Exercise the exported assembly ABI with a generated, deterministic font."""
import ctypes as C
from pathlib import Path
import subprocess
import tempfile
import unittest

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

ROOT = Path(__file__).resolve().parents[1]

class Bitmap(C.Structure):
    _fields_ = [("data", C.c_void_p), ("width", C.c_uint), ("height", C.c_uint),
                ("stride", C.c_uint), ("left", C.c_int), ("top", C.c_int),
                ("advance", C.c_int), ("format", C.c_uint), ("reserved", C.c_uint)]

class Font(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="sfnt-test-")
        cls.work = Path(cls.temp.name)
        output = cls.work / "sfnt.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wl,-Bsymbolic",
                        "-Wa,-I" + str(ROOT / "include"), str(ROOT / "src/font.s"),
                        str(ROOT / ".asmr/lib/libimagecodecs.a"), "-o", str(output)], check=True)
        cls.lib = C.CDLL(str(output))
        cls.lib.font_open.argtypes = [C.c_char_p, C.c_uint]
        cls.lib.font_open.restype = C.c_long
        cls.lib.font_open_mapped.argtypes = [C.c_char_p, C.c_uint]
        cls.lib.font_open_mapped.restype = C.c_long
        cls.lib.font_close.argtypes = [C.c_void_p]
        cls.lib.font_trim_scratch.argtypes = []
        cls.lib.font_trim_scratch.restype = C.c_int
        cls.lib.font_glyph.argtypes = [C.c_void_p, C.c_uint]
        cls.lib.font_glyph.restype = C.c_uint
        cls.lib.font_metrics.argtypes = [C.c_void_p, C.c_uint, C.c_void_p]
        cls.lib.font_metrics.restype = C.c_long
        cls.lib.font_raster.argtypes = [C.c_void_p, C.c_uint, C.c_uint, C.c_uint]
        cls.lib.font_raster.restype = C.c_long
        cls.lib.font_hint_glyph.argtypes = [C.c_void_p, C.c_uint, C.c_uint,
                                           C.c_uint, C.c_uint, C.c_uint]
        cls.lib.font_hint_glyph.restype = C.c_long
        cls.fixture = cls.work / "fixture.ttf"
        order = [".notdef", "space", "A"]
        glyphs = {}
        for name in order:
            pen = TTGlyphPen(None)
            if name != "space":
                pen.moveTo((80, 0)); pen.lineTo((300, 700)); pen.lineTo((520, 0)); pen.closePath()
            glyphs[name] = pen.glyph()
        font = FontBuilder(1000, isTTF=True)
        font.setupGlyphOrder(order)
        font.setupCharacterMap({32: "space", 65: "A"})
        font.setupGlyf(glyphs)
        font.setupHorizontalMetrics({name: (600, 0) for name in order})
        font.setupHorizontalHeader(ascent=800, descent=-200)
        font.setupNameTable({"familyName": "SFNT Test", "styleName": "Regular",
                            "uniqueFontIdentifier": "SFNT Test Regular",
                            "fullName": "SFNT Test Regular", "psName": "SFNTTest-Regular"})
        font.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
        font.setupPost(); font.setupMaxp(); font.save(cls.fixture)
        cls.font_bytes = cls.fixture.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.fixture.write_bytes(self.font_bytes)
        self.face = self.lib.font_open(bytes(self.fixture), 0)
        self.assertGreater(self.face, 0)

    def tearDown(self):
        self.lib.font_close(self.face)

    def test_lookup_metrics_and_antialiased_raster(self):
        self.assertEqual(self.lib.font_glyph(self.face, 65), 2)
        self.assertEqual(self.lib.font_glyph(self.face, 0x10FFFF), 0)
        metrics = (C.c_int * 4)()
        self.assertEqual(self.lib.font_metrics(self.face, 20, metrics), 0)
        self.assertGreater(metrics[0], 0); self.assertGreater(metrics[1], 0)
        address = self.lib.font_raster(self.face, 2, 20, 0)
        self.assertGreater(address, 0)
        bitmap = Bitmap.from_address(address)
        self.assertEqual(bitmap.format, 0)
        self.assertGreater(bitmap.width, 0); self.assertGreater(bitmap.height, 0)
        self.assertLessEqual(bitmap.width, 32); self.assertLessEqual(bitmap.height, 32)
        pixels = C.string_at(bitmap.data, bitmap.stride * bitmap.height)
        self.assertTrue(any(pixels)); self.assertTrue(any(0 < alpha < 255 for alpha in pixels))

    def test_glyph_hint_preserves_owned_face_and_cached_pixels(self):
        hint = self.lib.font_hint_glyph
        before = C.string_at(self.face, 512)
        self.fixture.write_bytes(b'')
        self.assertGreater(hint(self.face, 2, 24, 0, 0xffffff, 8), 0)
        self.assertEqual(C.string_at(self.face, 512), before)
        address = self.lib.font_raster(self.face, 2, 24, 0)
        self.assertGreater(address, 0)
        descriptor = C.string_at(address, C.sizeof(Bitmap))
        bitmap = Bitmap.from_address(address)
        pixels = C.string_at(bitmap.data, bitmap.stride * bitmap.height)
        self.assertEqual(hint(self.face, 2, 24, 0, 0x123456, 8), 0)
        self.assertGreater(hint(self.face, 0, 32, 5, 0xffffff, 8), 0)
        for args in ((None, 2, 24, 0, 0, 8), (self.face + 1, 2, 24, 0, 0, 8),
                     (self.face, 3, 24, 0, 0, 8), (self.face, 2, 3, 0, 0, 8),
                     (self.face, 2, 257, 0, 0, 8), (self.face, 0, 32, 0, 0, 0),
                     (self.face, 1, 24, 0, 0, 8)):
            self.assertEqual(hint(*args), 0)
        self.assertEqual(C.string_at(self.face, 512), before)
        self.assertEqual(C.string_at(address, len(descriptor)), descriptor)
        self.assertEqual(C.string_at(bitmap.data, len(pixels)), pixels)

    def test_glyph_hint_budget_covers_the_whole_owned_span(self):
        from fontTools.ttLib import TTFont
        path = self.work / 'hint-large.ttf'
        with TTFont(self.fixture) as font:
            pen = TTGlyphPen(None)
            pen.moveTo((0, 0))
            for index in range(2400):
                pen.lineTo((600 if index & 1 else 0, (index * 37) % 700))
            pen.closePath()
            font['glyf']['A'] = pen.glyph()
            font.save(path)
        face = self.lib.font_open(bytes(path), 0)
        self.assertGreater(face, 0)
        try:
            before = C.string_at(face, 512)
            pages = self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, 8)
            self.assertGreater(pages, 1)
            self.assertLessEqual(pages, 8)
            self.assertEqual(self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, pages - 1), 0)
            self.assertEqual(C.string_at(face, 512), before)
        finally:
            self.lib.font_close(face)

    def test_glyph_hint_cff_requires_prepared_face_and_keeps_its_state(self):
        from fontTools.pens.t2CharStringPen import T2CharStringPen
        order = ['.notdef', 'space', 'A']
        strings = {}
        for name in order:
            pen = T2CharStringPen(600, None)
            if name != 'space':
                pen.moveTo((80, 0)); pen.lineTo((300, 700)); pen.lineTo((520, 0)); pen.closePath()
            strings[name] = pen.getCharString()
        font = FontBuilder(1000, isTTF=False)
        font.setupGlyphOrder(order)
        font.setupCharacterMap({32: 'space', 65: 'A'})
        font.setupCFF('HintTest', {'FullName': 'Hint Test'}, strings, {})
        font.setupHorizontalMetrics({name: (600, 0) for name in order})
        font.setupHorizontalHeader(ascent=800, descent=-200)
        font.setupNameTable({'familyName': 'Hint Test', 'styleName': 'Regular'})
        font.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
        font.setupPost(); font.setupMaxp()
        path = self.work / 'hint-cff.otf'
        font.save(path)
        face = self.lib.font_open(bytes(path), 0)
        oracle = self.lib.font_open(bytes(path), 0)
        self.assertGreater(face, 0); self.assertGreater(oracle, 0)
        try:
            before = C.string_at(face, 512)
            self.assertEqual(self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, 8), 0)
            self.assertEqual(C.string_at(face, 512), before)
            self.assertGreater(self.lib.font_raster(face, 0, 24, 0), 0)
            before = C.string_at(face, 512)
            self.assertGreater(self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, 8), 0)
            self.assertEqual(C.string_at(face, 512), before)
            self.assertEqual(self.font_result(face), self.font_result(oracle))
        finally:
            self.lib.font_close(oracle); self.lib.font_close(face)

    def test_glyph_hint_bitmap_records_and_colr_fallback(self):
        import struct
        import zlib
        from fontTools.colorLib.builder import buildCOLR, buildCPAL
        from fontTools.ttLib import TTFont, newTable
        from fontTools.ttLib.tables.DefaultTable import DefaultTable
        from fontTools.ttLib.tables.sbixGlyph import Glyph
        from fontTools.ttLib.tables.sbixStrike import Strike

        def chunk(tag, payload):
            return (struct.pack('>I', len(payload)) + tag + payload +
                    struct.pack('>I', zlib.crc32(tag + payload)))
        raw = (b'\x00' + bytes((255, 32, 0, 255)) * 4) * 3
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 4, 3, 8, 6, 0, 0, 0)) +
               chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
        for kind in ('sbix', 'cbdt', 'colr'):
            path = self.work / ('hint-' + kind + '.ttf')
            with TTFont(self.fixture) as font:
                if kind == 'sbix':
                    table = newTable('sbix'); table.version = 1; table.flags = 1
                    strike = Strike(ppem=64, resolution=96)
                    strike.glyphs = {'A': Glyph(glyphName='A', originOffsetX=2, originOffsetY=5,
                                               graphicType='png ', imageData=png)}
                    table.strikes = {64: strike}; font['sbix'] = table
                elif kind == 'cbdt':
                    glyph = struct.pack('>BBbbBI', 3, 4, 2, 8, 64, len(png)) + png
                    cbdt = DefaultTable('CBDT'); cbdt.data = struct.pack('>I', 0x30000) + glyph
                    cblc = DefaultTable('CBLC')
                    strike = struct.pack('>IIII', 56, 24, 1, 0) + bytes(24)
                    strike += struct.pack('>HHBBBB', 2, 2, 64, 64, 32, 1)
                    cblc.data = (struct.pack('>II', 0x30000, 1) + strike + struct.pack('>HHI', 2, 2, 8) +
                                 struct.pack('>HHIII', 1, 17, 4, 0, len(glyph)))
                    font['CBDT'], font['CBLC'] = cbdt, cblc
                else:
                    font['COLR'] = buildCOLR({'A': [('.notdef', 0)]}, version=0)
                    font['CPAL'] = buildCPAL([[(1., 0., 0., 1.)]])
                font.save(path)
            face = self.lib.font_open(bytes(path), 0)
            oracle = self.lib.font_open(bytes(path), 0)
            self.assertGreater(face, 0); self.assertGreater(oracle, 0)
            try:
                before = C.string_at(face, 512)
                pages = self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, 8)
                self.assertEqual(pages == 0, kind == 'colr')
                self.assertEqual(C.string_at(face, 512), before)
                self.assertEqual(self.font_result(face), self.font_result(oracle))
                self.assertEqual(self.lib.font_hint_glyph(face, 2, 24, 0, 0xffffff, 8), 0)
            finally:
                self.lib.font_close(oracle); self.lib.font_close(face)

    def test_idle_trim_keeps_owned_face_cached_bitmap_and_next_raster(self):
        address=self.lib.font_raster(self.face,2,24,0)
        self.assertGreater(address,0)
        bitmap=Bitmap.from_address(address)
        descriptor=C.string_at(address,C.sizeof(Bitmap))
        pixels=C.string_at(bitmap.data,bitmap.stride*bitmap.height)
        self.assertTrue(any(pixels))
        self.fixture.write_bytes(b'')
        for _ in range(3):
            self.assertEqual(self.lib.font_trim_scratch(),0)
            self.assertEqual(self.lib.font_glyph(self.face,65),2)
            self.assertEqual(C.string_at(address,len(descriptor)),descriptor)
            self.assertEqual(C.string_at(bitmap.data,len(pixels)),pixels)
            self.assertEqual(self.lib.font_raster(self.face,2,24,0),address)
        # A cache miss after trimming rebuilds the outline work arrays.
        fresh=self.lib.font_raster(self.face,0,33,5)
        self.assertGreater(fresh,0)
        result=Bitmap.from_address(fresh)
        self.assertGreater(result.width,0)
        self.assertTrue(any(C.string_at(result.data,result.stride*result.height)))

    def test_full_grayscale_cache_retains_its_last_descriptor_across_trim(self):
        # Empty glyphs exercise every descriptor without exhausting the pixel
        # arena first. Three faces supply more than 2048 distinct cache keys.
        others = [self.lib.font_open(bytes(self.fixture), 0) for _ in range(2)]
        try:
            self.assertTrue(all(face > 0 for face in others))
            records = []
            for face in [self.face, *others]:
                for pixels in range(4, 257):
                    for style in (0, 1, 4, 5):
                        if len(records) == 2048:
                            overflow = (face, pixels, style)
                            break
                        address = self.lib.font_raster(face, 1, pixels, style)
                        self.assertGreater(address, 0)
                        records.append((face, pixels, style, address,
                                        C.string_at(address, C.sizeof(Bitmap))))
                    else:
                        continue
                    break
                else:
                    continue
                break
            self.assertEqual(len(records), 2048)
            self.assertEqual(len({row[3] for row in records}), 2048)
            for _ in range(3):
                self.assertEqual(self.lib.font_trim_scratch(), 0)
                for index in (0, 1, 31, 63, 1023, 2046, 2047):
                    face, pixels, style, address, descriptor = records[index]
                    self.assertEqual(C.string_at(address, len(descriptor)), descriptor)
                    self.assertEqual(self.lib.font_raster(face, 1, pixels, style), address)
            face, pixels, style = overflow
            self.assertEqual(self.lib.font_raster(face, 1, pixels, style), records[0][3])
        finally:
            for face in others:
                if face > 0:
                    self.lib.font_close(face)

    def test_deep_composite_rejection_preserves_live_cache_after_trim(self):
        from fontTools.ttLib import TTFont

        path = self.work / 'deep-composite.ttf'
        with TTFont(self.fixture) as font:
            previous = 'A'
            order = list(font.getGlyphOrder())
            for depth in range(1, 17):
                name = 'depth' + str(depth)
                pen = TTGlyphPen(font['glyf'].glyphs)
                pen.addComponent(previous, (1, 0, 0, 1, 1, 0))
                font['glyf'][name] = pen.glyph()
                font['hmtx'].metrics[name] = (600, 0)
                order.append(name)
                previous = name
            font.setGlyphOrder(order)
            font.save(path)
        face = self.lib.font_open(bytes(path), 0)
        self.assertGreater(face, 0)
        try:
            # Depth 15 fits; depth 16 writes the seventeenth matrix before
            # the existing recursion guard rejects the nested outline.
            address = self.lib.font_raster(face, order.index('depth15'), 24, 0)
            self.assertGreater(address, 0)
            bitmap = Bitmap.from_address(address)
            descriptor = C.string_at(address, C.sizeof(Bitmap))
            pixels = C.string_at(bitmap.data, bitmap.stride * bitmap.height)
            self.assertTrue(any(pixels))
            for _ in range(3):
                self.assertEqual(self.lib.font_trim_scratch(), 0)
                self.assertLess(self.lib.font_raster(face, order.index('depth16'), 24, 0), 0)
                self.assertEqual(C.string_at(address, len(descriptor)), descriptor)
                self.assertEqual(C.string_at(bitmap.data, len(pixels)), pixels)
                self.assertEqual(self.lib.font_raster(face, order.index('depth15'), 24, 0), address)
        finally:
            self.lib.font_close(face)

    def test_open_snapshot_survives_source_truncation(self):
        self.fixture.write_bytes(b"")
        self.assertEqual(self.lib.font_glyph(self.face, 65), 2)
        self.assertGreater(self.lib.font_raster(self.face, 2, 24, 0), 0)


    def test_reflink_snapshot_is_lazy_and_survives_truncation(self):
        import errno
        import fcntl
        import mmap
        import os

        with tempfile.TemporaryDirectory(prefix="sfnt-cow-", dir="/var/tmp") as directory:
            path = Path(directory) / "large.ttf"
            path.write_bytes(self.font_bytes)
            size = 8 * 1024 * 1024
            sentinel = b"unfaulted snapshot tail"
            with path.open("r+b") as source:
                source.truncate(size)
                source.seek(size - mmap.PAGESIZE)
                source.write(sentinel)
                source.flush()
                try:
                    descriptor = os.open("/var/tmp", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600)
                    try:
                        fcntl.ioctl(descriptor, 0x40049409, source.fileno())
                    finally:
                        os.close(descriptor)
                except OSError as error:
                    if error.errno in (errno.EOPNOTSUPP, errno.ENOTTY, errno.EXDEV, errno.EINVAL):
                        self.skipTest("the fixture filesystem does not support reflink")
                    raise
            before_fds = len(list(Path("/proc/self/fd").iterdir()))
            face = self.lib.font_open(bytes(path), 0)
            self.assertGreater(face, 0)
            try:
                self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before_fds)
                address = C.c_void_p.from_address(face).value
                pages = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
                residency = (C.c_ubyte * pages)()
                libc = C.CDLL(None, use_errno=True)
                self.assertEqual(libc.mincore(C.c_void_p(address), C.c_size_t(size), residency), 0)
                self.assertLess(sum(value & 1 for value in residency), pages // 10)
                self.assertEqual(residency[-1] & 1, 0)
                path.write_bytes(b"")
                self.assertEqual(C.string_at(address + size - mmap.PAGESIZE, len(sentinel)), sentinel)
                self.assertEqual(self.lib.font_glyph(face, 65), 2)
                self.assertGreater(self.lib.font_raster(face, 2, 24, 0), 0)
            finally:
                self.lib.font_close(face)
            self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before_fds)

    def test_collection_snapshots_survive_truncation_and_other_face_close(self):
        from fontTools.ttLib import TTCollection, TTFont

        with tempfile.TemporaryDirectory(prefix="sfnt-collection-", dir="/var/tmp") as directory:
            path = Path(directory) / "fixture.ttc"
            collection = TTCollection()
            collection.fonts = [TTFont(self.fixture), TTFont(self.fixture)]
            collection.save(path)
            collection.close()
            faces = [opener(bytes(path), index) for index, opener in
                     enumerate((self.lib.font_open, self.lib.font_open_mapped))]
            try:
                self.assertTrue(all(face > 0 for face in faces))
                path.write_bytes(b"")
                self.lib.font_close(faces[0])
                faces[0] = 0
                self.assertEqual(self.lib.font_glyph(faces[1], 65), 2)
                self.assertGreater(self.lib.font_raster(faces[1], 2, 24, 0), 0)
            finally:
                for face in faces:
                    if face > 0:
                        self.lib.font_close(face)

    def assert_last_face_releases_bitmap_storage(self, path, expected_format):
        import errno
        import mmap

        libc = C.CDLL(None, use_errno=True)
        libc.mincore.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p]
        libc.mincore.restype = C.c_int
        residency = C.c_ubyte()
        pages = set()

        def raster(face, bitmap_format):
            address = self.lib.font_raster(face, 2, 24, 0)
            self.assertGreater(address, 0)
            bitmap = Bitmap.from_address(address)
            self.assertEqual(bitmap.format, bitmap_format)
            self.assertGreater(bitmap.width * bitmap.height, 0)
            self.assertTrue(any(C.string_at(bitmap.data, bitmap.stride * bitmap.height)))
            pages.add(bitmap.data & -mmap.PAGESIZE)

        # A color raster also uses outline storage for COLR layers. Record a
        # grayscale page explicitly so both independent caches are checked.
        raster(self.face, 0)
        other = self.lib.font_open(bytes(path), 0)
        self.assertGreater(other, 0)
        try:
            raster(other, expected_format)
            self.lib.font_close(self.face)
            self.face = 0
            for page in pages:
                self.assertEqual(libc.mincore(page, mmap.PAGESIZE, C.byref(residency)), 0)
            raster(other, expected_format)
            self.lib.font_close(other)
            other = 0
            for page in pages:
                C.set_errno(0)
                self.assertEqual(libc.mincore(page, mmap.PAGESIZE, C.byref(residency)), -1)
                self.assertEqual(C.get_errno(), errno.ENOMEM)
            self.face = self.lib.font_open(bytes(path), 0)
            self.assertGreater(self.face, 0)
            raster(self.face, expected_format)
        finally:
            if other > 0:
                self.lib.font_close(other)

    def test_last_face_releases_grayscale_cache_and_reopens(self):
        self.assert_last_face_releases_bitmap_storage(self.fixture, 0)

    def test_last_face_releases_color_cache_and_reopens(self):
        from fontTools.colorLib.builder import buildCOLR, buildCPAL
        from fontTools.ttLib import TTFont

        path = self.work / "color.ttf"
        with TTFont(self.fixture) as font:
            font["COLR"] = buildCOLR({"A": [(".notdef", 0)]}, version=0)
            font["CPAL"] = buildCPAL([[(1.0, 0.0, 0.0, 1.0)]])
            font.save(path)
        self.assert_last_face_releases_bitmap_storage(path, 1)

    def snapshot_mapping(self, face):
        address = C.c_void_p.from_address(face).value
        for line in Path("/proc/self/maps").read_text().splitlines():
            fields = line.split(maxsplit=5)
            low, high = (int(value, 16) for value in fields[0].split("-"))
            if low <= address < high:
                self.assertEqual(fields[1], "r--p")
                return fields
        self.fail("owned font snapshot has no mapping")

    def font_result(self, face):
        glyph = self.lib.font_glyph(face, 65)
        self.assertEqual(glyph, 2)
        metrics = (C.c_int * 4)()
        self.assertEqual(self.lib.font_metrics(face, 24, metrics), 0)
        address = self.lib.font_raster(face, glyph, 24, 0)
        self.assertGreater(address, 0)
        bitmap = Bitmap.from_address(address)
        return (tuple(metrics), tuple(getattr(bitmap, name) for name, _ in Bitmap._fields_[1:]),
                C.string_at(bitmap.data, bitmap.stride * bitmap.height))

    def test_small_open_policy_uses_the_real_clone_entry(self):
        # Count entry to the real helper. Its openat/ioctl/mmap/fallback remain
        # unchanged; no ptrace support or fake successful clone is required.
        source = (ROOT / "src/font.s").read_text()
        marker = ".Lf_snapshot_clone:\n"
        self.assertEqual(source.count(marker), 1)
        source = source.replace(marker, marker + "    incq .Ltest_clone_calls(%rip)\n")
        source += ("\n.section .bss\n.balign 8\n.globl sfnt_test_clone_calls\n"
                   "sfnt_test_clone_calls:\n.Ltest_clone_calls: .skip 8\n")
        assembly = self.work / "font-clone-entry.s"
        assembly.write_text(source)
        output = self.work / "font-clone-entry.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wl,-Bsymbolic",
                        "-Wa,-I" + str(ROOT / "include"), str(assembly),
                        str(ROOT / ".asmr/lib/libimagecodecs.a"), "-o", str(output)], check=True)
        library = C.CDLL(str(output))
        calls = C.c_ulonglong.in_dll(library, "sfnt_test_clone_calls")
        library.font_close.argtypes = [C.c_void_p]
        library.font_close.restype = None
        self.assertLess(len(self.font_bytes), 1048576)
        for entry, expected in (("font_open", 0), ("font_open_mapped", 1), ("font_open", 0)):
            with self.subTest(entry=entry, previous_calls=calls.value):
                opener = getattr(library, entry)
                opener.argtypes = [C.c_char_p, C.c_uint]
                opener.restype = C.c_long
                before = calls.value
                face = opener(bytes(self.fixture), 0)
                self.assertGreater(face, 0)
                try:
                    self.assertEqual(calls.value - before, expected)
                    if entry == "font_open":
                        self.assertEqual(int(self.snapshot_mapping(face)[4]), 0)
                finally:
                    library.font_close(face)


        boundary = self.work / "threshold.ttf"
        for size, expected in ((1048575, 0), (1048576, 1), (1048577, 1)):
            with self.subTest(default_size=size):
                boundary.write_bytes(self.font_bytes)
                with boundary.open("r+b") as fixture:
                    fixture.truncate(size)
                before = calls.value
                face = library.font_open(bytes(boundary), 0)
                self.assertGreater(face, 0)
                try:
                    self.assertEqual(calls.value - before, expected)
                finally:
                    library.font_close(face)

    def test_mapped_small_snapshot_is_file_backed_and_owned(self):
        import errno
        import fcntl
        import mmap
        import os

        size = 512 * 1024
        sentinel = b"small immutable snapshot tail"
        payload = self.font_bytes + bytes(size - len(self.font_bytes) - len(sentinel)) + sentinel
        expected = self.font_result(self.face)
        with tempfile.TemporaryDirectory(prefix="sfnt-small-cow-", dir="/var/tmp") as directory:
            path = Path(directory) / "small.ttf"
            path.write_bytes(payload)
            with path.open("rb") as source:
                try:
                    descriptor = os.open("/var/tmp", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600)
                    try:
                        fcntl.ioctl(descriptor, 0x40049409, source.fileno())
                    finally:
                        os.close(descriptor)
                except OSError as error:
                    if error.errno in (errno.EOPNOTSUPP, errno.ENOTTY, errno.EXDEV, errno.EINVAL):
                        self.skipTest("the fixture filesystem does not support reflink")
                    raise
            before_fds = len(list(Path("/proc/self/fd").iterdir()))
            face = self.lib.font_open_mapped(bytes(path), 0)
            self.assertGreater(face, 0)
            try:
                self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before_fds)
                mapping = self.snapshot_mapping(face)
                self.assertGreater(int(mapping[4]), 0)
                self.assertTrue(mapping[5].startswith(str(Path("/var/tmp").resolve()) + "/"))
                self.assertTrue(mapping[5].endswith(" (deleted)"))
                address = C.c_void_p.from_address(face).value
                self.assertEqual(C.c_ulonglong.from_address(face + 8).value, size)
                pages = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
                residency = (C.c_ubyte * pages)()
                libc = C.CDLL(None, use_errno=True)
                self.assertEqual(libc.mincore(C.c_void_p(address), C.c_size_t(size), residency), 0)
                self.assertEqual(residency[-1] & 1, 0)
                path.write_bytes(b"")
                # This first read of the tail and complete F_DATA occurs only
                # after truncation. An ordinary source mmap cannot pass.
                self.assertEqual(C.string_at(address + size - len(sentinel), len(sentinel)), sentinel)
                self.assertEqual(C.string_at(address, size), payload)
                self.assertEqual(self.font_result(face), expected)
            finally:
                self.lib.font_close(face)
            self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before_fds)

    def test_mapped_unsupported_source_falls_back_to_owned_anonymous_copy(self):
        import os

        if not hasattr(os, "memfd_create"):
            self.skipTest("Linux memfd fixture support is unavailable")
        # shmem cannot be reflinked into the /var/tmp filesystem. This is a
        # private test source, not a replacement storage strategy for fonts.
        descriptor = os.memfd_create("sfnt-fallback-test", os.MFD_CLOEXEC)
        payload = self.font_bytes + b"untouched fallback tail"
        expected = self.font_result(self.face)
        face = 0
        try:
            self.assertEqual(os.write(descriptor, payload), len(payload))
            before_fds = len(list(Path("/proc/self/fd").iterdir()))
            path = ("/proc/self/fd/" + str(descriptor)).encode()
            face = self.lib.font_open_mapped(path, 0)
            self.assertGreater(face, 0)
            self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before_fds)
            self.assertEqual(int(self.snapshot_mapping(face)[4]), 0)
            address = C.c_void_p.from_address(face).value
            self.assertEqual(C.c_ulonglong.from_address(face + 8).value, len(payload))
            os.ftruncate(descriptor, 0)
            self.assertEqual(C.string_at(address, len(payload)), payload)
            self.assertEqual(self.font_result(face), expected)
        finally:
            if face > 0:
                self.lib.font_close(face)
            os.close(descriptor)

    def test_mixed_open_entries_preserve_face_capacity(self):
        import errno

        faces = []
        try:
            # setUp already holds one of the unchanged 64 face slots.
            for index in range(63):
                opener = self.lib.font_open_mapped if index & 1 else self.lib.font_open
                face = opener(bytes(self.fixture), 0)
                self.assertGreater(face, 0)
                faces.append(face)
            self.assertEqual(self.lib.font_open(bytes(self.fixture), 0), -errno.EMFILE)
            self.assertEqual(self.lib.font_open_mapped(bytes(self.fixture), 0), -errno.EMFILE)
            self.lib.font_close(faces.pop())
            face = self.lib.font_open_mapped(bytes(self.fixture), 0)
            self.assertGreater(face, 0)
            faces.append(face)
            self.assertEqual(self.lib.font_glyph(face, 65), 2)
        finally:
            for face in faces:
                self.lib.font_close(face)


    def test_invalid_font_and_collection_are_rejected(self):
        bad = self.work / "invalid.ttf"; bad.write_bytes(b"invalid font")
        for opener in (self.lib.font_open, self.lib.font_open_mapped):
            self.assertLess(opener(bytes(bad), 0), 0)
            self.assertLess(opener(bytes(self.fixture), 1), 0)

if __name__ == "__main__":
    unittest.main()
