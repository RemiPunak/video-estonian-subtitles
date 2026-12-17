"""SRT + hardsub OCR liitmine, kõnelejasildid ja ASS-väljund; OCR, võrk, DeepL ja Claude mockitud."""
import contextlib
import io
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import srt  # noqa: E402

import ass_out  # noqa: E402
import hardsub_ocr  # noqa: E402
import pipeline  # noqa: E402
import srt_utils  # noqa: E402


def cue(i, a, b, text):
    return srt.Subtitle(i, timedelta(seconds=a), timedelta(seconds=b), text)


class SpeakerLabels(unittest.TestCase):
    def strip(self, *texts):
        subs = [cue(i, i, i + 1, t) for i, t in enumerate(texts, 1)]
        return [s.content for s in srt_utils.strip_speaker_labels(subs)]

    def test_labels_removed_speech_kept(self):
        self.assertEqual(self.strip("WAAD: Hello there", "WAAD (speaking Arabic): Come here",
                                    "HAMZA (chuckling): Funny"), ["Hello there", "Come here", "Funny"])

    def test_empty_after_label_drops_cue(self):
        self.assertEqual(self.strip("WAAD (speaking Arabic):", "Kept"), ["Kept"])

    def test_common_words_before_colon_kept(self):
        for t in ("OK: fine", "NO: way", "I SAID: stop", "NOTE: 10:30 pm", "YES: sure"):
            self.assertEqual(self.strip(t), [t])
        self.assertEqual(self.strip("MAN AND WOMAN: hi", "HAMZA (laughs): go"), ["hi", "go"])

    def test_music_and_names_intact(self):
        self.assertEqual(self.strip("♪ la la ♪", "Waad is here", "I told Hamza: go", "- WAAD: Yes\n- No"),
                         ["♪ la la ♪", "Waad is here", "I told Hamza: go", "- Yes\n- No"])


class Merge(unittest.TestCase):
    def test_overlap_prefers_ocr_gap_keeps_srt(self):
        ocr = [cue(1, 10, 14, "Where are we going?")]
        base = [cue(1, 10.2, 13.8, "Different english speech"),  # kaetud -> OCR
                cue(2, 20, 22, "Only in the SRT")]              # auk -> SRT
        m = srt_utils.merge_hardsub(base, ocr)
        self.assertEqual([s.content for s in m], ["Where are we going?", "Only in the SRT"])
        self.assertEqual([s.index for s in m], [1, 2])

    def test_duplicate_dropped_on_small_overlap(self):
        ocr = [cue(1, 10, 12, "We have to leave now")]
        base = [cue(1, 11.5, 15, "We have to leave now.")]  # kattuvus < 50 %, aga sama tekst
        self.assertEqual(len(srt_utils.merge_hardsub(base, ocr)), 1)

    def test_small_overlap_different_text_kept_and_sorted(self):
        ocr = [cue(1, 10, 12, "Alpha beta gamma")]
        base = [cue(1, 11.5, 15, "Completely other words"), cue(2, 1, 2, "Early")]
        m = srt_utils.merge_hardsub(base, ocr)
        self.assertEqual([s.content for s in m], ["Early", "Alpha beta gamma", "Completely other words"])


class AssOut(unittest.TestCase):
    def test_time_format(self):
        self.assertEqual(ass_out.ass_time(timedelta(hours=1, minutes=2, seconds=3.456)), "1:02:03.46")
        self.assertEqual(ass_out.ass_time(timedelta(seconds=0.5)), "0:00:00.50")

    def test_file_content(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.et.ass"
            ass_out.write_ass(p, [cue(1, 1, 2.5, "Tere\nmaailm"), cue(2, 3, 4, "{x}Teine")], 1920, 1080)
            text = p.read_text(encoding="utf-8-sig")
        self.assertIn("PlayResX: 1920", text)
        self.assertIn("PlayResY: 1080", text)
        style = next(l for l in text.splitlines() if l.startswith("Style:")).split(",")
        self.assertEqual(style[15], "3")   # BorderStyle
        self.assertEqual(style[18], "2")   # Alignment
        self.assertIn("Dialogue: 1,0:00:01.00,0:00:02.50,Default,,0,0,0,,Tere\\Nmaailm", text)
        self.assertIn("Dialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,{\\an7\\pos(", text)  # kattev riba
        self.assertIn(",(x)Teine", text)


SRT_TEXT = "1\n00:00:10,000 --> 00:00:14,000\nWAAD (speaking Arabic): Hello there my friend\n"


class PipelineFlow(unittest.TestCase):
    def run_flow(self, hardsub, untranslated=False, extract_error=None, probe_error=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        video = d / "Film.mkv"
        video.write_bytes(b"x")
        (d / "Film.en.srt").write_text(SRT_TEXT, encoding="utf-8")

        def fake_extract(v, work, max_seconds=None):
            if extract_error:
                raise extract_error
            p = work / "o.hardsub.en.srt"
            p.write_text("1\n00:00:30,000 --> 00:00:33,000\nWhere are we going now?\n", encoding="utf-8")
            return p

        def fake_translate(source, *a, **k):
            fin = {i: ("Tere" if untranslated else "Tere, " + str(i)) for i in source}
            if untranslated:
                fin = dict(source)
            return dict(fin), fin

        args = SimpleNamespace(source=None, engine="deepl", model="m", keep_intermediate=False, no_plex=True,
                               no_online=True, force=False)
        patches = [
            mock.patch.object(hardsub_ocr, "detect", return_value=hardsub),
            mock.patch.object(hardsub_ocr, "extract", side_effect=fake_extract),
            mock.patch.object(hardsub_ocr, "_probe", return_value=(1280, 720, 100.0), side_effect=probe_error),
            mock.patch.object(pipeline, "translate_texts", side_effect=fake_translate),
            mock.patch.object(pipeline, "retranslate_missing", side_effect=lambda s, f, *a, **k: pipeline.untranslated(s, f)),
        ]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            try:
                pipeline.translate_video(video, args, None)
            except SystemExit:
                pass
        return d

    def test_hardsub_writes_srt_and_ass_merged(self):
        d = self.run_flow(True)
        subs = srt.parse((d / "Film.et.srt").read_text(encoding="utf-8"))
        self.assertEqual(len(list(subs)), 2)
        ass = (d / "Film.et.ass").read_text(encoding="utf-8-sig")
        self.assertIn("PlayResY: 720", ass)
        self.assertEqual(ass.count("Dialogue:"), 4)

    def test_no_hardsub_no_ass_and_srt_unchanged_flow(self):
        d = self.run_flow(False)
        self.assertTrue((d / "Film.et.srt").exists())
        self.assertFalse((d / "Film.et.ass").exists())
        self.assertEqual(len(list(srt.parse((d / "Film.et.srt").read_text(encoding="utf-8")))), 1)

    def test_extract_error_continues_srt_only(self):
        d = self.run_flow(True, extract_error=RuntimeError("tesseract"))
        self.assertEqual(len(list(srt.parse((d / "Film.et.srt").read_text(encoding="utf-8")))), 1)
        self.assertFalse((d / "Film.et.ass").exists())

    def test_probe_error_skips_ass_keeps_srt(self):
        d = self.run_flow(True, probe_error=OSError("ffprobe"))
        self.assertTrue((d / "Film.et.srt").exists())
        self.assertFalse((d / "Film.et.ass").exists())

    def test_untranslated_blocks_both_outputs(self):
        d = self.run_flow(True, untranslated=True)
        self.assertFalse((d / "Film.et.srt").exists())
        self.assertFalse((d / "Film.et.ass").exists())


if __name__ == "__main__":
    unittest.main()
