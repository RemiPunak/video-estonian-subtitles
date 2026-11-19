"""Ühised ffmpeg-abifunktsioonid (heli ekstraheerimine)."""
from __future__ import annotations

import subprocess
from pathlib import Path


def audio_f32le_cmd(video: Path) -> list[str]:
    """ffmpeg-käsk: mono 16 kHz f32le PCM stdout'i (Whisperi ja VAD sisend)."""
    return ["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]


def extract_audio_pcm(video: Path) -> bytes:
    """Tagastab video heli toorbaitidena; ffmpeg'i veaga tõstab CalledProcessError."""
    return subprocess.run(audio_f32le_cmd(video), capture_output=True, check=True).stdout
