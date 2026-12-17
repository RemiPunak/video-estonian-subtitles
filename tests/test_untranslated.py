"""Tõlkimata (ingliskeelsete) ridade tuvastus ja korduskatse; kõik mockitud, päris kutseid pole."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pipeline  # noqa: E402
import polish_claude  # noqa: E402
import srt_utils  # noqa: E402
import translate_deepl  # noqa: E402

SRT = """1
00:00:01,000 --> 00:00:02,000
Hello there

2
00:00:03,000 --> 00:00:04,000
What are you doing here?

3
00:00:05,000 --> 00:00:06,000
See you tomorrow, my friend
"""
ET = {1: "Tere", 2: "Mida sa siin teed?", 3: "Näeme homme, mu sõber"}


class Detect(unittest.TestCase):
    def check(self, final, src=None):
        return pipeline.untranslated({1: src or final}, {1: final})

    def test_flags_english(self):
        self.assertEqual(self.check("What are you doing here?", "Mida?"), [1])
        self.assertEqual(self.check("I think this is the end of it."), [1])

    def test_flags_empty_missing_identical(self):
        self.assertEqual(pipeline.untranslated({1: "a b c d"}, {}), [1])
        self.assertEqual(pipeline.untranslated({1: "a b c d"}, {1: " "}), [1])
        self.assertEqual(self.check("Nothing special lives here", "Nothing special lives here"), [1])

    def test_ignores_estonian_names_music_numbers(self):
        for text in ["Mida sa siin teed?", "Ma ei tea, mis see on.", "Tänan, kallis!",
                     "John", "New York", "Oh!", "♪ Crazy ♪", "♪ la la la the end ♪", "1984", "...", "- 12:30?"]:
            self.assertEqual(self.check(text, "x y z w"), [], text)

    def test_identical_names_exempt(self):
        for text in ["Sama.", "Hamza?", "Waad al-Kateab", "Hamza Al Kateab", "Channel 4 Television Corporation MMXIX"]:
            self.assertEqual(self.check(text, text), [], text)

    def test_identical_title_case_english_flagged(self):
        for text in ["Help Me Please", "Get Out Now", "Oh My God", "Thank You Very Much", "Good Morning Everyone",
                     "Not Today Sama", "Come With Me", "Let Us Go Home"]:
            self.assertEqual(self.check(text, text), [1], text)

    def test_estonian_not_flagged(self):
        for text in ["Olin 18-aastane.", "Oh jumal!"]:
            self.assertEqual(self.check(text, "x y z w"), [], text)

    def test_identical_english_sentence_flagged(self):
        self.assertEqual(self.check("I think this is the end of it.", "I think this is the end of it."), [1])
        self.assertEqual(self.check("Where are you going now", "Where are you going now"), [1])

    def test_empty_translation_flagged_for_real_source(self):
        self.assertEqual(pipeline.untranslated({1: "Where are you going now"}, {1: ""}), [1])
        self.assertEqual(pipeline.untranslated({1: "Where are you going now"}, {}), [1])

    def test_empty_after_clean_speaker_label_not_flagged(self):
        self.assertEqual(pipeline.untranslated({1: "ELMER FUDD:"}, {}), [])
        self.assertEqual(pipeline.untranslated({1: srt_utils.clean("ELMER FUDD:")}, {1: ""}), [])
        self.assertEqual(pipeline.untranslated({1: "ELMER FUDD:"}, {1: ""}), [])

    def test_identical_french_not_flagged(self):
        self.assertEqual(pipeline.untranslated({1: "Je ne sais pas."}, {1: "Je ne sais pas."}), [])

    def test_describe_lists_cue_source_translation(self):
        src, fin = {5: "Where are you going now"}, {5: ""}
        msg = pipeline.describe_untranslated(src, fin, [5])
        self.assertIn("#5", msg)
        self.assertIn("Where are you going now", msg)


class Flow(unittest.TestCase):
    def run_video(self, answers):
        """`answers`: iga Claude-kutse vastus {id: tekst}. Tagastab (kaust, väljundi tee, kutsete arv)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "src.srt").write_text(SRT, encoding="utf-8")
        video = d / "Film.mkv"
        calls = []

        def ask(cmd, prompt):
            calls.append(prompt)
            ans = answers[min(len(calls), len(answers)) - 1]
            return {"structured_output": {"lines": [{"id": i, "text": t} for i, t in ans.items()]}}, ""

        args = SimpleNamespace(source=None, engine="hybrid", model="m", keep_intermediate=False, no_plex=True)
        with mock.patch.object(pipeline, "get_source", return_value=(d / "src.srt", "EN")), \
                mock.patch("hardsub_ocr.detect", return_value=False), \
                mock.patch.object(translate_deepl, "translate", return_value={}), \
                mock.patch.object(polish_claude, "_claude_cmd", return_value=["claude"]), \
                mock.patch.object(polish_claude, "_ask", side_effect=ask):
            try:
                pipeline.translate_video(video, args, None)
                err = None
            except SystemExit as e:
                err = e
        return d, err, calls

    def test_retry_fixes_missing_line(self):
        d, err, calls = self.run_video([{1: "Tere", 2: "Mida sa siin teed?"}, {3: "Näeme homme, mu sõber"}])
        self.assertIsNone(err)
        out = d / "Film.et.srt"
        self.assertTrue(out.exists())
        self.assertFalse((d / "Film.et.partial.srt").exists())
        self.assertEqual([s.content for s in srt_utils.read_srt(out)][2], "Näeme homme, mu sõber")

    def test_persistent_failure_writes_partial_and_exits(self):
        d, err, calls = self.run_video([{1: "Tere", 2: "Mida sa siin teed?"}])
        self.assertIsNotNone(err)
        self.assertIn("#3", str(err))
        self.assertIn("See you tomorrow, my friend", str(err))
        self.assertFalse((d / "Film.et.srt").exists())
        self.assertTrue((d / "Film.et.partial.srt").exists())


class BatchRetry(unittest.TestCase):
    def test_polish_retries_batch_on_id_mismatch(self):
        replies = [{1: "Tere"}, {1: "Tere", 2: "Maailm"}]
        calls = []

        def ask(cmd, prompt):
            calls.append(prompt)
            ans = replies[len(calls) - 1]
            return {"structured_output": {"lines": [{"id": i, "text": t} for i, t in ans.items()]}}, ""

        with mock.patch.object(polish_claude, "_claude_cmd", return_value=["claude"]), \
                mock.patch.object(polish_claude, "_ask", side_effect=ask):
            res = polish_claude.polish({1: "Hello", 2: "World"}, {1: "", 2: ""}, "F")
        self.assertEqual(res, {1: "Tere", 2: "Maailm"})
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
