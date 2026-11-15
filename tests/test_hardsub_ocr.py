"""Põletatud subtiitrite OCR-i testid (unittest, päris videot pole vaja)."""
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hardsub_ocr as h  # noqa: E402

DT = 0.25


def seq(*items):
    """(tekst, kaadrite arv) -> [(aeg, tekst)] sammuga DT."""
    out, t = [], 0.0
    for text, n in items:
        for _ in range(n):
            out.append((t, text))
            t += DT
    return out, t


class BuildCues(unittest.TestCase):
    def test_similar_texts_merge(self):
        res, end = seq(("Good morning, today we", 4), ("Good morning, today we.", 4), ("", 2))
        cues = h.build_cues(res, end)
        self.assertEqual(len(cues), 1)
        self.assertAlmostEqual(cues[0][0], 0.0)
        self.assertAlmostEqual(cues[0][1], 2.0)  # lõpp = hetk, mil tekst kadus

    def test_changes_split(self):
        res, end = seq(("Hello there my friend", 4), ("How are you doing today", 4))
        cues = h.build_cues(res, end)
        self.assertEqual([c[2] for c in cues], ["Hello there my friend", "How are you doing today"])
        self.assertAlmostEqual(cues[0][1], cues[1][0])

    def test_short_and_junk_dropped(self):
        res, end = seq(("Blink of text", 1), ("", 3), ("~ ' . : |", 8), ("Proper subtitle line", 6))
        cues = h.build_cues(res, end)
        self.assertEqual([c[2] for c in cues], ["Proper subtitle line"])

    def test_gap_in_same_text_merges(self):
        res, end = seq(("I will see you tomorrow", 4), ("", 1), ("I will see you tomorrow", 4))
        self.assertEqual(len(h.build_cues(res, end)), 1)

    def test_most_common_text_wins(self):
        res, end = seq(("Wc will leave now", 1), ("We will leave now", 5))
        self.assertEqual(h.build_cues(res, end)[0][2], "We will leave now")


JUNK_CUES = ["ey I", "a oo", "vad", 'ig BLA”', "oa wy mee", "nen oe", "ra ee", "iy", "ail", "aa", "Le a",
             "aan", "os", "a ory", "we"]


class JunkFilter(unittest.TestCase):
    def test_ocr_junk_cues_dropped(self):
        for t in JUNK_CUES:
            self.assertTrue(h.is_junk(t), t)

    def test_real_short_and_long_sentences_kept(self):
        for t in ["Yes.", "I definitely took part in it.", "We were there.", "No.", "Is there a building?"]:
            self.assertFalse(h.is_junk(t), t)

    def test_junk_prefix_stripped(self):
        cases = {
            "wr You feel a bit like god": "You feel a bit like god",
            "as Hamas's brutality": "Hamas's brutality",
            "ee But you created the tool.": "But you created the tool.",
            "ss If you want": "If you want",
            "I Is there a building": "Is there a building",
            "I Yes.": "Yes.",
            "| Yes.": "Yes.",
            "I definitely took part": "I definitely took part",
            "We were there": "We were there",
        }
        for raw, want in cases.items():
            self.assertEqual(h._clean(raw), want, raw)

    def test_junk_line_dropped_next_to_real_short_line(self):
        self.assertEqual(h._clean("ite: r) I\nYes."), "Yes.")
        self.assertFalse(h.is_junk(h._clean("ite: r) I\nYes.")))
        self.assertEqual(h._clean("xx qq\nBrothers!"), "Brothers!")
        for t in ["ail", "aa", "iy"]:
            self.assertTrue(h.is_junk(t), t)

    def test_junk(self):
        for t in ["", "  ", "~ ' . : |", "12 34 56", "x", "| | | I |", "!!! ??? ...", "a\n-"]:
            self.assertTrue(h.is_junk(t), t)

    def test_real_text(self):
        for t in ["Good morning.", "- You know this?\n- Yeah?", "Oh.", "It's fine, I think."]:
            self.assertFalse(h.is_junk(t), t)

    def test_plausible_needs_two_words(self):
        self.assertTrue(h.plausible_english("Hello there"))
        self.assertFalse(h.plausible_english("Hello"))

    def test_clean_strips_edge_noise(self):
        self.assertEqual(h._clean("' I definitely took part ‘\n  a\n"), "I definitely took part")


@unittest.skipUnless(shutil.which("tesseract") or Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe").exists(),
                     "Tesseract puudub")
class OcrRendered(unittest.TestCase):
    def test_reads_rendered_white_text(self):
        import tempfile

        import numpy as np
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("L", (1920, 238), 0)
        try:
            font = ImageFont.truetype("arial.ttf", 48)
        except OSError:
            font = ImageFont.load_default(48)
        ImageDraw.Draw(img).text((500, 80), "Good morning, my friend.", fill=255, font=font)
        mask = h._binarize(np.array(img))
        self.assertTrue(h._bright_ok(mask))
        exe, tessdata = h._tesseract()
        with tempfile.TemporaryDirectory() as d:
            text = h._ocr(exe, tessdata, h._ocr_image(mask, h.DETECT_SCALE), Path(d), "t")
        self.assertTrue(h.plausible_english(text), text)
        self.assertIn("morning", text.lower())

    def test_black_band_is_not_text(self):
        import numpy as np
        self.assertFalse(h._bright_ok(h._binarize(np.zeros((238, 1920), dtype=np.uint8))))


if __name__ == "__main__":
    unittest.main()
