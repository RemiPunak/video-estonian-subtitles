"""DeepL kvoot otsas: tõlge langeb Claude'i peale (kõik mockitud, päris kutseid pole)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import deepl  # noqa: E402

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

    def test_claude_fills_missing_lines(self):
        prompts = []

        def ask(cmd, prompt):
            prompts.append(prompt)
            return {"structured_output": {"lines": [{"id": 2, "text": "Tere B"}, {"id": 3, "text": "Tere C"}]}}, ""

        source = {1: "Hello A", 2: "Hello B", 3: "Hello C"}
        draft = {1: "Tere A"}
        missing = [i for i in source if not draft.get(i)]
        with mock.patch.object(polish_claude, "_claude_cmd", return_value=["claude"]), \
                mock.patch.object(polish_claude, "_ask", side_effect=ask):
            done = polish_claude.polish(source, {i: "" for i in missing}, "Film")
        draft.update(done)
        self.assertEqual(draft, {1: "Tere A", 2: "Tere B", 3: "Tere C"})
        self.assertEqual(len(prompts), 1)
        self.assertIn("nullist", prompts[0])


if __name__ == "__main__":
    unittest.main()
