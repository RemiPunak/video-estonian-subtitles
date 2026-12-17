"""DeepL kvoot otsas: tõlge langeb Claude'i peale (kõik mockitud, päris kutseid pole)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import deepl  # noqa: E402

import pipeline  # noqa: E402
import polish_claude  # noqa: E402
import translate_deepl  # noqa: E402


def usage(count, limit):
    return SimpleNamespace(character=SimpleNamespace(valid=True, count=count, limit=limit))


def translator(count, limit, translate_text):
    return mock.Mock(get_usage=lambda: usage(count, limit), translate_text=translate_text)


def ok(text, **kw):
    return SimpleNamespace(text=text.replace("Hello", "Tere"))


class Quota(unittest.TestCase):
    def setUp(self):
        translate_deepl.BATCH = 1
        self.addCleanup(setattr, translate_deepl, "BATCH", 40)

    def run_deepl(self, tr, texts):
        with mock.patch.object(translate_deepl, "_translator", return_value=tr):
            return translate_deepl.translate(texts)

    def test_usage_full_skips_deepl(self):
        tt = mock.Mock()
        res = self.run_deepl(translator(500, 500, tt), {1: "Hello", 2: "Hello"})
        self.assertEqual(res, {})
        tt.assert_not_called()

    def test_remaining_not_covering_partial(self):
        res = self.run_deepl(translator(0, 5, ok), {1: "Hello", 2: "Hello"})
        self.assertEqual(list(res), [1])  # teine partii ei mahu kvooti

    def test_exception_midway_keeps_done_lines(self):
        calls = []

        def tt(text, **kw):
            calls.append(text)
            if len(calls) == 2:
                raise deepl.QuotaExceededException("456")
            return ok(text)

        res = self.run_deepl(translator(0, 10**6, tt), {1: "Hello", 2: "Hello", 3: "Hello"})
        self.assertEqual(list(res), [1])
        self.assertEqual(len(calls), 2)

    def test_other_errors_propagate(self):
        def tt(text, **kw):
            raise deepl.ConnectionException("net")

        with self.assertRaises(deepl.ConnectionException):
            self.run_deepl(translator(0, 10**6, tt), {1: "Hello"})

    def run_translate_texts(self, engine, answer):
        """DeepL tõlkis ainult 1. rea; `answer` on Claude'i vastus {id: tekst}."""
        prompts = []

        def ask(cmd, prompt):
            prompts.append(prompt)
            return {"structured_output": {"lines": [{"id": i, "text": t} for i, t in answer.items()]}}, ""

        source = {1: "Hello A", 2: "Hello B", 3: "Hello C"}
        with mock.patch.object(translate_deepl, "translate", return_value={1: "Tere A"}), \
                mock.patch.object(polish_claude, "_claude_cmd", return_value=["claude"]), \
                mock.patch.object(polish_claude, "_ask", side_effect=ask), \
                mock.patch.object(polish_claude, "polish", wraps=polish_claude.polish) as polish:
            draft, final = pipeline.translate_texts(source, "Film", engine, "m", "EN")
        return draft, final, prompts, polish

    def test_claude_fills_missing_lines(self):
        draft, final, prompts, polish = self.run_translate_texts("deepl", {2: "Tere B", 3: "Tere C"})
        self.assertEqual(draft, {1: "Tere A", 2: "Tere B", 3: "Tere C"})
        self.assertEqual(final, draft)
        self.assertEqual(len(prompts), 1)
        self.assertIn("nullist", prompts[0])
        self.assertEqual(polish.call_args.args[1], {2: "", 3: ""})  # ainult puuduvad read

    def test_hybrid_fallback_is_a_single_polish_pass(self):
        draft, final, prompts, polish = self.run_translate_texts("hybrid", {1: "Tere, A", 2: "Tere B"})
        polish.assert_called_once()
        self.assertEqual(polish.call_args.args[1], {1: "Tere A", 2: "", 3: ""})  # puuduvad read tühja mustandiga
        self.assertEqual(len(prompts), 2)  # + partii korduskatse, kui id-d ei kattu
        self.assertIn("nullist", prompts[0])
        # 3. rida jäi Claude'ilt tulemata -> lähtetekst, tühje ridu pole
        self.assertEqual(final, {1: "Tere, A", 2: "Tere B", 3: "Hello C"})
        self.assertEqual(draft, {1: "Tere A", 2: "Tere B", 3: "Hello C"})

    def test_hybrid_without_fallback_polishes_deepl_draft(self):
        full = {1: "Tere A", 2: "Tere B"}
        with mock.patch.object(translate_deepl, "translate", return_value=dict(full)), \
                mock.patch.object(polish_claude, "polish", return_value={1: "Tere, A", 2: "Tere B"}) as polish:
            draft, final = pipeline.translate_texts({1: "Hello A", 2: "Hello B"}, "Film", "hybrid", "m", "DE")
        polish.assert_called_once_with({1: "Hello A", 2: "Hello B"}, full, "Film", model="m", source_lang="DE")
        self.assertEqual((draft, final), (full, {1: "Tere, A", 2: "Tere B"}))

if __name__ == "__main__":
    unittest.main()
