"""Ühe video töötlus: tasuta eestikeelne SRT, tõlge (DeepL + Claude), vajadusel kinnitatud Whisper.

CLI on failis estsub.py, kogu läbimine failis library.py.
"""
from __future__ import annotations

import argparse
import copy
import re
import shutil
import sys
import tempfile
from pathlib import Path

import media
import srt_utils
from source import WhisperNeeded, find_local, get_source, is_estonian_audio


def movie_title(video: Path) -> str:
    return media.parse_title(video)[0]


def confirm(question: str) -> bool:
    """Küsib jah/ei. Vaikimisi EI; mitte-interaktiivses keskkonnas alati EI."""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        return input(f"{question} [j/N] ").strip().lower() in {"j", "jah", "y", "yes"}
    except EOFError:
        return False


def refresh_plex(video: Path, args: argparse.Namespace) -> None:
    if not getattr(args, "no_plex", False):
        import plex
        plex.refresh_folder(video.parent)


def try_free_estonian(video: Path, args: argparse.Namespace, online_cache: dict | None) -> bool:
    """1. samm (tasuta): kohalik või internetist valmis eestikeelne SRT. True = fail kirjutatud."""
    out = media.et_srt_path(video)
    if local_et := find_local(video, "et"):
        et = srt_utils.read_srt(local_et)
        srt_utils.write_srt(out, [_rewrap(s) for s in et])
        print(f"Valmis (kohalik eestikeelne {local_et.relative_to(video.parent)}, tõlget polnud vaja): {out}  ({len(et)} subtiitrit)")
        refresh_plex(video, args)
        return True
    if online_cache is not None:
        import online
        print("Otsin internetist valmis eestikeelseid subtiitreid...")
        if et := online.find_synced(video, "est", online_cache):
            srt_utils.write_srt(out, [_rewrap(s) for s in et])
            print(f"Valmis (internetist, tõlget polnud vaja): {out}  ({len(et)} subtiitrit)")
            refresh_plex(video, args)
            return True
    return False


def translate_texts(source: dict[int, str], title: str, engine: str, model: str,
                    src_lang: str = "EN") -> tuple[dict[int, str], dict[int, str]]:
    """Tõlkeahel ilma failideta: DeepL -> (hybrid) Claude. Tagastab (mustand, lõpptekst).

    Kui DeepL kvoot sai otsa, tõlgib puuduvad read Claude; read, mida ka Claude ei tagastanud,
    jäävad lähteteksti kujule. Mõlemas tagastatud sõnastikus on kõik `source` id-d."""
    from translate_deepl import translate
    draft = translate(source, src_lang)
    missing = [i for i in source if not draft.get(i)]  # DeepL kvoot sai otsa: ülejäänu tõlgib Claude

    if engine == "hybrid":
        from polish_claude import polish
        if missing:  # puuduvad read tühja mustandiga samasse läbimisse, mitte eraldi Claude'i ringi
            draft = {i: draft.get(i) or "" for i in source}
        final = polish(source, draft, title, model=model, source_lang=src_lang)
        for i in missing:
            final[i] = final.get(i) or source[i]
        # DeepL-i mustandit neil ridadel pole: vahefail ja muudatuste loendur ei tohi näha tühja rida
        return {i: draft[i] or final[i] for i in draft}, final

    if missing:
        from polish_claude import polish as claude_translate
        done = claude_translate(source, {i: "" for i in missing}, title, model=model, source_lang=src_lang)
        draft.update({i: done.get(i) or source[i] for i in missing})
    return draft, draft


def translate_video(video: Path, args: argparse.Namespace, online_cache: dict | None,
                    allow_whisper: bool = False, whisper_only: bool = False) -> None:
    """2. samm: lähtetekst (inglise) -> DeepL -> Claude. Tõstab WhisperNeeded, kui allikat pole
    ja allow_whisper on False. whisper_only=True jätab tasuta allikate kaskaadi vahele (see on
    juba läbi käidud ja ei andnud midagi)."""
    out = media.et_srt_path(video)
    work = Path(tempfile.mkdtemp(prefix="estsub_"))
    try:
        src_path, src_lang = get_source(video, work, args.source, online_cache, allow_whisper=allow_whisper,
                                       whisper_only=whisper_only)
        subs = srt_utils.read_srt(src_path)
        if not subs:
            raise SystemExit("Lähtesubtiitrid on tühjad.")
        source = {s.index: srt_utils.clean(s.content) for s in subs}
        source = {i: t for i, t in source.items() if t}
        print(f"Subtiitreid: {len(source)}, märke: {sum(map(len, source.values())):,}")

        draft, final = translate_texts(source, movie_title(video), args.engine, args.model, src_lang)

        if args.keep_intermediate:
            keep = video.parent / "_work"
            keep.mkdir(exist_ok=True)
            shutil.copy(src_path, keep / f"{video.stem}.source.srt")
            srt_utils.write_srt(keep / f"{video.stem}.et.deepl.srt", _apply(subs, draft))

        result = _apply(subs, final)
        srt_utils.write_srt(out, result)
        changed = sum(1 for i in final if final[i] != draft[i])
        print(f"Valmis: {out}  ({len(result)} subtiitrit, Claude muutis {changed} rida)")
        refresh_plex(video, args)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def whisper_estimate(video: Path) -> str:
    from source import duration_seconds
    mins = duration_seconds(video) / 60
    # large-v3 GPU peal umbes 8x reaalajast + mudeli laadimine; CPU on mitu korda aeglasem
    return f"film {mins:.0f} min, hinnanguliselt {mins / 8:.0f}-{mins / 4:.0f} min GPU-l (esimesel korral +3 GB mudeli allalaadimine)"


def ask_whisper(video: Path) -> bool:
    """Whisper on kallis: käivitub ainult selge jah-vastusega, filmi kaupa."""
    print(f"  Tasuta lähtesubtiitreid ei leitud: {video.name}")
    print(f"  Kõnetuvastus Whisperiga: {whisper_estimate(video)}.")
    return confirm("  Kas käivitan kõnetuvastuse?")


def process(video: Path, args: argparse.Namespace) -> None:
    """Ühe video töö (paremklõps): tasuta samm, tõlge, vajadusel kinnitatud Whisper."""
    out = media.et_srt_path(video)
    if out.exists() and not args.force:
        print(f"{out.name} on juba olemas (--force kirjutab üle).")
        return
    print(f"\n=== {video.name} ===")
    if not args.force and not args.source and is_estonian_audio(video):
        print("Filmi heli on eesti keeles, subtiitreid pole vaja.")
        return

    online_cache = None if args.no_online else {}
    if not args.source and try_free_estonian(video, args, online_cache):
        return
    try:
        translate_video(video, args, online_cache, allow_whisper=False)
    except WhisperNeeded:
        if not ask_whisper(video):
            print("Whisperit ei käivitatud. Subtiitreid ei tehtud.")
            raise SystemExit(1)
        translate_video(video, args, online_cache, allow_whisper=True, whisper_only=True)


def _rewrap(s):
    # Inimese tehtud subtiitri reamurrud jäävad alles, murrame ainult üle pika rea
    if any(len(line) > srt_utils.MAX_LINE + 8 for line in s.content.splitlines()):
        s.content = srt_utils.wrap(srt_utils.clean(s.content))
    return s


def _apply(subs, texts: dict[int, str]):
    res = []
    for s in subs:
        if s.index in texts:
            n = copy.copy(s)
            n.content = srt_utils.wrap(texts[s.index])
            res.append(n)
    return res
