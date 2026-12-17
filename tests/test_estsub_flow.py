"""Päris orkestreerimistee (pipeline.process -> try_free_estonian -> translate_video) testid.

Mockitud on ainult välised piirid: ffprobe, DeepL klient, `claude -p`, OpenSubtitles, Plex, Whisper/OCR.
Failid kirjutatakse ajutisse kausta.
"""
import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import deepl  # noqa: E402
import numpy as np  # noqa: E402
import srt  # noqa: E402

import hardsub_ocr  # noqa: E402
import library  # noqa: E402
import online  # noqa: E402
import pipeline  # noqa: E402
import plex  # noqa: E402
import polish_claude  # noqa: E402
import source  # noqa: E402
import srt_utils  # noqa: E402
import translate_deepl  # noqa: E402

EN_LINES = ["Hello A", "Hello B", "Hello C", "Hello D"]


def make_args(**kw):
    base = dict(no_online=True, no_plex=False, force=False, source=None, engine="deepl",
                model="m", keep_intermediate=False)
    base.update(kw)
    return argparse.Namespace(**base)


def make_srt(lines):
    return srt.compose([
        srt.Subtitle(i, timedelta(seconds=i * 2), timedelta(seconds=i * 2 + 1), text)
        for i, text in enumerate(lines, start=1)
    ])


def fake_translate(texts, source_lang="EN"):
    return {i: t.replace("Hello", "Tere") for i, t in texts.items()}


def fake_ask(skip=()):
    """`claude -p` asendus: tagastab iga küsitud id kohta "ET <originaal>", v.a. `skip` id-d."""
    prompts = []

    def ask(cmd, prompt):
        prompts.append(prompt)
        payload = json.loads(prompt[prompt.index("{"):])
        lines = [{"id": row["id"], "text": "ET " + row["en"]} for row in payload["toimeta"] if row["id"] not in skip]
        return {"structured_output": {"lines": lines}}, ""

    return ask, prompts


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.video = self.dir / "Film.mkv"
        self.video.write_bytes(b"x")
        self.out = self.dir / "Film.et.srt"
        # Välised piirid, mida ükski test päriselt ei tohi puudutada
        for target, attr, kw in [
            (pipeline, "is_estonian_audio", dict(return_value=False)),
            (plex, "refresh_folder", dict(return_value=True)),
            (source, "extract_embedded", dict(return_value=None)),
            (source, "transcribe", dict(side_effect=AssertionError("Whisper käivitus"))),
            (source, "duration_seconds", dict(return_value=5400.0)),
            (hardsub_ocr, "detect", dict(return_value=False)),
            (online, "search", dict(side_effect=AssertionError("võrgukutse"))),
            (online, "search_subdl", dict(side_effect=AssertionError("võrgukutse"))),
            (polish_claude, "_claude_cmd", dict(return_value=["claude"])),
            (polish_claude, "_ask", dict(side_effect=AssertionError("claude -p kutse"))),
            (translate_deepl, "_translator", dict(side_effect=AssertionError("DeepL kutse"))),
        ]:
            p = mock.patch.object(target, attr, **kw)
            setattr(self, attr.lstrip("_"), p.start())
            self.addCleanup(p.stop)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def write_en(self, lines=EN_LINES):
        (self.dir / "Film.en.srt").write_text(make_srt(lines), encoding="utf-8")

    def result(self):
        return [s.content for s in srt.parse(self.out.read_text(encoding="utf-8"))]

    def test_existing_et_srt_is_skipped(self):
        self.write_en()
        self.out.write_text(make_srt(["Vana tekst"]), encoding="utf-8")
        with mock.patch.object(translate_deepl, "translate") as tr:
            pipeline.process(self.video, make_args())
        tr.assert_not_called()
        self.assertEqual(self.result(), ["Vana tekst"])
        self.refresh_folder.assert_not_called()

    def test_force_overwrites_existing_et_srt(self):
        self.write_en()
        self.out.write_text(make_srt(["Vana tekst"]), encoding="utf-8")
        with mock.patch.object(translate_deepl, "translate", side_effect=fake_translate) as tr:
            pipeline.process(self.video, make_args(force=True))
        tr.assert_called_once()
        self.assertEqual(self.result(), ["Tere A", "Tere B", "Tere C", "Tere D"])
        self.refresh_folder.assert_called_once_with(self.dir)

    def test_local_estonian_is_used_without_translation(self):
        self.write_en()
        (self.dir / "Film.est.srt").write_text(make_srt(["Kohalik A", "Kohalik B"]), encoding="utf-8")
        with mock.patch.object(translate_deepl, "translate") as tr:
            pipeline.process(self.video, make_args())
        tr.assert_not_called()
        self.assertEqual(self.result(), ["Kohalik A", "Kohalik B"])

    def test_online_estonian_is_used_without_translation(self):
        self.write_en()
        found = list(srt.parse(make_srt(["Netist A", "Netist B"])))
        with mock.patch.object(online, "find_synced", return_value=found) as fs, \
                mock.patch.object(translate_deepl, "translate") as tr:
            pipeline.process(self.video, make_args(no_online=False))
        fs.assert_called_once()
        self.assertEqual(fs.call_args.args[:2], (self.video, "est"))
        tr.assert_not_called()
        self.assertEqual(self.result(), ["Netist A", "Netist B"])

    def test_whisper_needed_non_interactive_does_not_run_whisper(self):
        # Lähtesubtiitreid pole kuskil; stdin pole terminal -> kinnitus on alati EI
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: False)), \
                mock.patch.object(translate_deepl, "translate") as tr:
            with self.assertRaises(SystemExit) as cm:
                pipeline.process(self.video, make_args())
        self.assertEqual(cm.exception.code, 1)
        self.transcribe.assert_not_called()
        tr.assert_not_called()
        self.assertFalse(self.out.exists())

    def run_with_quota_ending_midway(self, engine, skip=(4,)):
        """DeepL tõlgib 1. rea, 2. partii juures saab kvoot otsa; Claude ei tagasta `skip` ridu."""
        self.write_en()
        calls = []

        def translate_text(text, **kw):
            calls.append(text)
            if len(calls) == 2:
                raise deepl.QuotaExceededException("456")
            return SimpleNamespace(text=text.replace("Hello", "Tere"))

        usage = SimpleNamespace(character=SimpleNamespace(valid=True, count=0, limit=10**6))
        self.translator.side_effect = None
        self.translator.return_value = mock.Mock(get_usage=lambda: usage, translate_text=translate_text)
        ask, prompts = fake_ask(skip=skip)
        self.ask.side_effect = ask
        with mock.patch.object(translate_deepl, "BATCH", 1):
            pipeline.process(self.video, make_args(engine=engine))
        return prompts

    def test_deepl_quota_midway_gives_complete_srt(self):
        prompts = self.run_with_quota_ending_midway("deepl")
        # 1: DeepL, 2-3: Claude, 4: Claude ei vastanud -> lähtetekst
        self.assertEqual(self.result(), ["Tere A", "ET Hello B", "ET Hello C", "Hello D"])
        self.assertEqual(len(prompts), 2)  # + partii korduskatse, kui id-d ei kattu

    def test_deepl_quota_midway_hybrid_gives_complete_srt(self):
        self.run_with_quota_ending_midway("hybrid")
        res = self.result()
        self.assertEqual(res, ["ET Hello A", "ET Hello B", "ET Hello C", "Hello D"])
        self.assertTrue(all(line.strip() for line in res))


class LibraryOnlineCache(unittest.TestCase):
    def test_reference_times_computed_per_video(self):
        """Regressioon: --library jagas ühte cache'i ja sünkroonis kõik videod esimese ajastuse vastu."""
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            videos = []
            for name in ("A", "B"):
                (Path(d) / name).mkdir()
                videos.append(Path(d) / name / f"{name}.mkv")
                videos[-1].write_bytes(b"x")
            ref = (np.array([1.0, 2.0, 3.0]), "subtiitrirada #2 (subrip)")
            with mock.patch.object(online, "search", return_value=[{"rating": 1}]),                     mock.patch.object(online, "search_subdl", return_value=[]), \
                    mock.patch.object(online, "download", return_value=None), \
                    mock.patch.object(online, "_video_fps", return_value=24.0), \
                    mock.patch.object(online.time, "sleep"), \
                    mock.patch.object(online, "reference_times", return_value=ref) as rt:
                remaining = library.phase1_free(videos, make_args(no_online=False))
                self.assertEqual(remaining, videos)
                self.assertEqual([c.args[0] for c in rt.call_args_list], videos)
                # Sama video teine otsing (nt est, siis eng) kasutab cache'i
                cache = {}
                online.find_synced(videos[0], "est", cache)
                online.find_synced(videos[0], "eng", cache)
                self.assertEqual(rt.call_count, 3)


if __name__ == "__main__":
    unittest.main()
