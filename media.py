"""Ühised meedia-abifunktsioonid: videofailide tuvastus, `.et.srt` tee, ffmpeg-heli."""
from __future__ import annotations

import subprocess
from pathlib import Path

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts"}


def is_video(path: Path) -> bool:
    """Laiend on videolaiend (tõstutundetu); faili olemasolu ei kontrolli."""
    return path.suffix.lower() in VIDEO_EXT


def is_sample(path: Path) -> bool:
    return "sample" in path.stem.lower()


def et_srt_path(video: Path) -> Path:
    return video.with_name(video.stem + ".et.srt")


def audio_f32le_cmd(video: Path) -> list[str]:
    """ffmpeg-käsk: mono 16 kHz f32le PCM stdout'i (Whisperi ja VAD sisend)."""
    return ["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]


def extract_audio_pcm(video: Path) -> bytes:
    """Tagastab video heli toorbaitidena; ffmpeg'i veaga tõstab CalledProcessError."""
    return subprocess.run(audio_f32le_cmd(video), capture_output=True, check=True).stdout
