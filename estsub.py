"""Teeb videole eestikeelse subtiitrifaili Film.et.srt (Plexi jaoks).

Kasutus:
    python estsub.py "D:\\Filmid\\Film (2020)\\Film.mkv"
    python estsub.py film.mkv --source film.en.srt --engine deepl
    python estsub.py --library "D:\\Torrent\\Video" "E:\\TorrentE" --exclude "E:\\TorrentE\\Game"
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path

import media
import pipeline
import polish_claude


def main() -> None:
    p = argparse.ArgumentParser(description="Eestikeelsed subtiitrid Plexi jaoks (DeepL + Claude).")
    p.add_argument("video", type=Path, nargs="?", help="videofail või kaust (töötleb kausta videod, alamkaustu mitte)")
    p.add_argument("--library", type=Path, nargs="+", metavar="JUUR",
                   help="käi läbi terve kogu (rekursiivselt), kolm faasi kinnitustega")
    p.add_argument("--exclude", type=Path, action="append", default=[], help="kaust, mida kogu läbimisel ei puudutata")
    p.add_argument("--yes-translate", action="store_true", help="kogu läbimisel kinnita tõlge automaatselt (Whisperile sellist lippu pole)")
    p.add_argument("--source", type=Path, help="kasuta seda ingliskeelset SRT faili")
    p.add_argument("--engine", choices=["hybrid", "deepl"], default="hybrid")
    p.add_argument("--model", default=polish_claude.DEFAULT_MODEL, help="Claude Code mudel järeltoimetuseks")
    p.add_argument("--no-online", action="store_true", help="ära otsi subtiitreid internetist")
    p.add_argument("--no-plex", action="store_true", help="ära käivita Plexi uuendust pärast subtiitrite kirjutamist")
    p.add_argument("--upload", action="store_true",
                   help="laadi olemasolev .et.srt üles opensubtitles.org-i (filmi kaupa kinnitusega); ei tõlgi")
    p.add_argument("--imdb", help="filmi IMDB ID üleslaadimiseks (nt tt1234567)")
    p.add_argument("--force", action="store_true", help="kirjuta olemasolev .et.srt üle")
    p.add_argument("--keep-intermediate", action="store_true", help="salvesta vahefailid kausta _work/")
    args = p.parse_args()

    if sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    if args.library:
        import library
        library.run(args)
        return
    if not args.video:
        p.error("anna videofail/kaust või --library JUUR")

    target: Path = args.video
    if target.is_dir():
        # Ainult kausta enda videod; alamkaustu (Featurettes jms) ei tõlgita kunagi
        videos = sorted(
            f for f in target.iterdir()
            if f.is_file() and media.is_video(f) and not media.is_sample(f)
        )
        if not videos:
            raise SystemExit(f"Kaustas pole videofaile: {target}")
        if args.source and len(videos) > 1:
            raise SystemExit("--source sobib ainult ühe videoga.")
    elif target.exists():
        if not media.is_video(target):
            raise SystemExit(f"Pole videofail, jätan vahele: {target.name}")
        videos = [target]
    else:
        raise SystemExit(f"Faili ei leitud: {target}")
    if args.upload:
        import upload
        for v in videos:
            print(f"\n=== {v.name} ===")
            upload.upload_video(v, args, pipeline.confirm)
        return
    for v in videos:
        pipeline.process(v, args)


def _log_manual(result: str, error: str = "") -> None:
    """Käsitsi käivituse kokkuvõte (aeg, käsk, tulemus, viga) faili logs/estsub_manual.log."""
    try:
        log_dir = Path(__file__).resolve().parent / "logs"
        log_dir.mkdir(exist_ok=True)
        with open(log_dir / "estsub_manual.log", "a", encoding="utf-8") as f:
            f.write(f"===== {datetime.now():%Y-%m-%d %H:%M:%S}  {' '.join(sys.argv[1:])}\n{result}\n")
            if error:
                f.write(error.rstrip() + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        code = e.code
        _log_manual("OK" if code in (None, 0) else "VIGA", "" if code in (None, 0) else str(code))
        raise
    except Exception:
        _log_manual("VIGA", traceback.format_exc())
        raise
    else:
        _log_manual("OK")
