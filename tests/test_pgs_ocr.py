"""pgs_ocr.py testid (Tesseractit ei käivitata, subprocess on mockitud)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

import pgs_ocr  # noqa: E402


class OcrOne(unittest.TestCase):
    def test_runs_tesseract_strips_lines_and_removes_png(self):
        seen = {}

        def run(cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw
            seen["png_existed"] = Path(cmd[1]).exists()
            return mock.Mock(stdout="  Tere \n\n maailm  \n")

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(pgs_ocr.subprocess, "run", side_effect=run):
            tmp = Path(d)
            text = pgs_ocr._ocr_one("tess.exe", "deu", Image.new("L", (4, 4), 255), tmp, "0_0")
            self.assertEqual(list(tmp.iterdir()), [])  # ajutine PNG kustutatud
        self.assertEqual(text, "Tere\nmaailm")
        self.assertTrue(seen["png_existed"])
        self.assertEqual(
            seen["cmd"],
            ["tess.exe", str(tmp / "0_0.png"), "stdout", "--tessdata-dir", str(pgs_ocr.TESSDATA_DIR),
             "-l", "deu", "--psm", "6"],
        )
        self.assertEqual(seen["kw"], dict(capture_output=True, text=True, encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
