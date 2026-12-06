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
        cls.lib.font_close.argtypes = [C.c_void_p]
        cls.lib.font_glyph.argtypes = [C.c_void_p, C.c_uint]
        cls.lib.font_glyph.restype = C.c_uint
        cls.lib.font_metrics.argtypes = [C.c_void_p, C.c_uint, C.c_void_p]
        cls.lib.font_metrics.restype = C.c_long
        cls.lib.font_raster.argtypes = [C.c_void_p, C.c_uint, C.c_uint, C.c_uint]
        cls.lib.font_raster.restype = C.c_long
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

    def test_open_snapshot_survives_source_truncation(self):
        self.fixture.write_bytes(b"")
        self.assertEqual(self.lib.font_glyph(self.face, 65), 2)
        self.assertGreater(self.lib.font_raster(self.face, 2, 24, 0), 0)

    def test_invalid_font_and_collection_are_rejected(self):
        bad = self.work / "invalid.ttf"; bad.write_bytes(b"invalid font")
        self.assertLess(self.lib.font_open(bytes(bad), 0), 0)
        self.assertLess(self.lib.font_open(bytes(self.fixture), 1), 0)

if __name__ == "__main__":
    unittest.main()
