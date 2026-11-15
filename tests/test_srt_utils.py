"""srt_utils.wrap testid."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import srt_utils  # noqa: E402


class Wrap(unittest.TestCase):
    def test_single_long_line_split_balanced(self):
        out = srt_utils.wrap("– Mul on abi vaja. Mu isa viidi Gazasse röövituna.")
        self.assertEqual(len(out.splitlines()), 2)
        self.assertTrue(all(len(l) <= srt_utils.MAX_LINE for l in out.splitlines()))

    def test_three_lines_reflowed_to_two(self):
        out = srt_utils.wrap("See on päris pikk lause\nmis oli kirjutatud\nkolmele reale ära")
        self.assertEqual(len(out.splitlines()), 2)
        self.assertEqual(out.replace("\n", " "), "See on päris pikk lause mis oli kirjutatud kolmele reale ära")

    def test_two_short_lines_kept(self):
        src = "Režissöörid: Yuval Abraham, Rachel Szor\nProdutsent: Harry Davies"
        self.assertEqual(srt_utils.wrap(src), src)

    def test_four_credit_lines_cut_at_original_boundary(self):
        src = ("Turundus: Julie Lupfer\nFestivalid ja reklaam: Anne-Laure Barbarit\n"
               "Koordineerimine: Victoire de Pous\nTehniline: Madeleine Lourenço")
        self.assertEqual(
            srt_utils.wrap(src),
            "Turundus: Julie Lupfer Festivalid ja reklaam: Anne-Laure Barbarit\n"
            "Koordineerimine: Victoire de Pous Tehniline: Madeleine Lourenço")

    def test_three_lines_cut_at_original_boundary(self):
        out = srt_utils.wrap("Ma ei teadnud, et see\njuhtub just täna õhtul,\nkui kõik teised juba magasid")
        self.assertEqual(out, "Ma ei teadnud, et see juhtub just täna õhtul,\nkui kõik teised juba magasid")

    def test_dialogue_two_speakers_kept(self):
        self.assertEqual(srt_utils.wrap("- Tere.\n- Tšau."), "- Tere.\n- Tšau.")
        self.assertEqual(srt_utils.wrap("- Tere. - Tšau."), "- Tere.\n- Tšau.")

    def test_short_unchanged(self):
        self.assertEqual(srt_utils.wrap("Tere, maailm."), "Tere, maailm.")

    def test_never_more_than_two_lines(self):
        out = srt_utils.wrap("sõna " * 40)
        self.assertEqual(len(out.splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
