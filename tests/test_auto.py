"""estsub_auto.py: kategooria filter, lukk, alamprotsess ja vigade logimine."""
import msvcrt
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import estsub_auto  # noqa: E402


def fake(code, lines=()):
    return mock.Mock(stdout=iter([l + "\n" for l in lines]), wait=lambda: code)


class Auto(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "logs"
        p = mock.patch.object(estsub_auto, "LOG_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def log(self):
        return (self.dir / "estsub_auto.log").read_text(encoding="utf-8")

    def test_skip_other_and_empty_category(self):
        with mock.patch.object(estsub_auto.subprocess, "Popen") as call:
            self.assertEqual(estsub_auto.run("x.mkv", "Pirn"), 0)
            self.assertEqual(estsub_auto.run("x.mkv", ""), 0)
        call.assert_not_called()
        self.assertIn("skip (kategooria 'Pirn')", self.log())
        self.assertIn("skip (kategooria '')", self.log())
        self.assertIn("===== ", self.log())

    def test_video_runs_estsub_and_propagates_exit(self):
        with mock.patch.object(estsub_auto.subprocess, "Popen", return_value=fake(3, ["tere"])) as call:
            self.assertEqual(estsub_auto.run("film.mkv", " video "), 3)
        args = call.call_args[0][0]
        self.assertTrue(args[2].endswith("estsub.py"))
        self.assertEqual(args[3], "film.mkv")
        self.assertNotEqual(call.call_args[1]["stdout"], None)
        self.assertEqual(call.call_args[1]["stdin"], estsub_auto.subprocess.DEVNULL)
        log = self.log()
        self.assertIn("  film.mkv  [ video ]", log)
        self.assertIn("----- exit 3", log)
        self.assertIn("\ntere\n", log)

    def test_waits_for_lock(self):
        self.dir.mkdir(parents=True)
        fd = os.open(self.dir / "estsub_auto.lock", os.O_RDWR | os.O_CREAT)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

        def release():
            time.sleep(0.3)
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            os.close(fd)

        t = threading.Thread(target=release)
        t.start()
        with mock.patch.object(estsub_auto, "WAIT_SECONDS", 0.05), \
                mock.patch.object(estsub_auto.subprocess, "Popen", return_value=fake(0)):
            self.assertEqual(estsub_auto.run("a.mkv", "Video"), 0)
        t.join()
        self.assertEqual(self.log().count("ootan, teine tõlge käib"), 1)
        self.assertIn("----- exit 0", self.log())

    def test_exception_is_logged(self):
        with mock.patch.object(estsub_auto.subprocess, "Popen", side_effect=RuntimeError("plahvatus")):
            self.assertEqual(estsub_auto.run("a.mkv", "Video"), 1)
        self.assertIn("RuntimeError: plahvatus", self.log())

    def test_concurrent_runs_do_not_corrupt_log(self):
        fake_target = Path(self.tmp.name) / "fake_estsub.py"
        fake_target.write_text(
            "import time\nfor i in range(4):\n    print('rida', i, flush=True)\n    time.sleep(0.3)\n",
            encoding="utf-8")
        env = dict(os.environ, ESTSUB_AUTO_LOG_DIR=str(self.dir), ESTSUB_AUTO_TARGET=str(fake_target),
                   ESTSUB_AUTO_WAIT="0.1")
        script = str(Path(estsub_auto.__file__))
        cmd = [sys.executable, script, r"C:\x\README.md", "Video"]
        procs = [subprocess.Popen(cmd, env=env), subprocess.Popen(cmd, env=env)]
        for p in procs:
            self.assertEqual(p.wait(timeout=30), 0)
        log = self.log()
        print("\n" + log)
        lines = log.splitlines()
        ok = [r"===== \d{4}-\d\d-\d\d \d\d:\d\d:\d\d  .*README\.md  \[Video\]", r"rida \d",
              r"ootan, teine tõlge käib\.\.\.", r"----- exit 0"]
        for l in lines:
            self.assertTrue(any(re.fullmatch(r, l) for r in ok), f"katkend: {l!r}")
        self.assertEqual(sum(l.startswith("===== ") for l in lines), 2)
        self.assertEqual(lines.count("----- exit 0"), 2)
        self.assertEqual(sum(l.startswith("rida") for l in lines), 8)


if __name__ == "__main__":
    unittest.main()
