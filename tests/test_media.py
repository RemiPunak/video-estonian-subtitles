"""media.py testid (ffmpeg'i ei käivitata)."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import media  # noqa: E402


class AudioExtract(unittest.TestCase):
    def test_cmd(self):
        self.assertEqual(
            media.audio_f32le_cmd(Path("a.mkv")),
            ["ffmpeg", "-v", "error", "-i", "a.mkv", "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        )

    def test_extract_returns_stdout_and_checks(self):
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout=b"xyz")) as run:
            self.assertEqual(media.extract_audio_pcm(Path("a.mkv")), b"xyz")
        run.assert_called_once_with(media.audio_f32le_cmd(Path("a.mkv")), capture_output=True, check=True)


if __name__ == "__main__":
    unittest.main()
