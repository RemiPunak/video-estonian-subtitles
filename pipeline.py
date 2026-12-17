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
import srt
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

RETRIES = 2  # korduskatsed tõlkimata ridadele enne `.et.partial.srt` kirjutamist

# Ingliskeelsed funktsioonisõnad; eesti keeles kattuvad sõnad (see, on, all, so, me) on meelega välja jäetud
_EN_WORDS = frozenset(
    "the and you your is are was were to of what this that it its in for with not have has had do does did "
    "i he she we they them his her our there here but if be been will would can could just don't i'm "
    "it's you're that's me my no yes from at by or an as how why when who where well oh".split()
) - {"me", "oh", "no", "yes", "well"}
# Laiem levinud inglise sõnade loend, kasutusel ainult nime-erandi kitsendamiseks (`_looks_english` seda ei kasuta);
# eesti keelega kattuvad sõnad (see, on, all, ma, me, sa, ta, et, kas, oh, nad, mind, end, so, no) on välja jäetud
_COMMON_EN = _EN_WORDS | frozenset(
    "please get got out now very good morning evening night day my god love come came with go going home let us "
    "not today tomorrow help thank thanks sorry hello hi bye goodbye take make look give know think say tell want "
    "need like see's people man woman life world way time right left little big old new never always again away "
    "back down up off over under into about after before because which what than then these those some any every "
    "more much many only also too still really maybe everyone everything nothing something anyone one two three "
    "mother father brother sister friend friends boy girl baby war peace stay stop wait run call open close "
    "feel find keep live die kill believe remember forget leave bring put show hear listen speak talk "
    "yeah okay ok mr mrs dear sir lord".split()
) - {"see's"}
_NAME_PARTICLES = frozenset("al el bin ibn abu de del la le van von der den da di".split())
_ET_LETTERS = re.compile("[õäöüšžÕÄÖÜŠŽ]")
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")


def _looks_english(text: str) -> bool:
    if _ET_LETTERS.search(text):
        return False
    words = [w.lower() for w in _WORD.findall(text)]
    hits = sum(w in _EN_WORDS for w in words)
    return len(words) >= 3 and hits >= 2 and hits / len(words) >= 0.25


def _exempt(text: str) -> bool:
    """Read, mida ei peagi tõlkima: muusika, numbrid/kirjavahemärgid, nimed ja lühikesed hüüded."""
    if "♪" in text or "♫" in text:
        return True
    words = _WORD.findall(text)
    if not words:  # ainult numbrid ja kirjavahemärgid
        return True
    if len(words) <= 2 and all(w[0].isupper() for w in words):  # pärisnimi või hüüe ("Oh!")
        return True
    # pikem nimi/tiitrirea moodi ("Waad al-Kateab", "Channel 4 Television Corporation MMXIX")
    return (len(words) <= 6 and not _looks_english(text)
            and not any(w.lower() in _COMMON_EN for w in words)
            and all(w[0].isupper() or w.lower() in _NAME_PARTICLES for w in words))


def _english_source(src: str) -> bool:
    """Lähe näeb ingliskeelne välja (muidu pole identne tõlge viga: nimi, prantsuse jms rida)."""
    return _looks_english(src) or any(w.lower() in _COMMON_EN for w in _WORD.findall(src))


def untranslated(source: dict[int, str], final: dict[int, str]) -> list[int]:
    """Id-d, mille tõlge puudub (päris lähte korral), on ingliskeelse lähtega identne või näeb ingliskeelne välja.

    Lähted, mis on pärast `clean()` tühjad või erandid (`_exempt`), jäetakse välja."""
    bad = []
    for i, src in source.items():
        src_clean = srt_utils.clean(src)
        if not src_clean:
            continue
        text = srt_utils.clean(final.get(i) or "")
        if not text:
            if not _exempt(src_clean):
                bad.append(i)
        elif _exempt(text):
            continue
        elif _looks_english(text) or (text.casefold() == src_clean.casefold() and _english_source(src_clean)):
            bad.append(i)
    return bad


def describe_untranslated(source: dict[int, str], final: dict[int, str], bad: list[int], limit: int = 20) -> str:
    """Rida iga lipustatud cue kohta: number, lähtetekst ja tõlge (kuni `limit` tükki)."""
    lines = [f"  #{i}: lähe={source.get(i, '')!r} tõlge={(final.get(i) or '')!r}" for i in bad[:limit]]
    if len(bad) > limit:
        lines.append(f"  ... ja veel {len(bad) - limit}")
    return "\n".join(lines)


def retranslate_missing(source: dict[int, str], final: dict[int, str], title: str, model: str,
                        src_lang: str = "EN", retries: int = RETRIES) -> list[int]:
    """Tõlgib tõlkimata read uuesti Claude'iga (kuni `retries` korda), uuendab `final` kohapeal.
    Tagastab ridade id-d, mis jäid ikka tõlkimata."""
    from polish_claude import polish
    bad = untranslated(source, final)
    for attempt in range(1, retries + 1):
        if not bad:
            break
        print(f"  Tõlkimata ridu {len(bad)}, kordan tõlget ({attempt}/{retries})...")
        done = polish({i: source[i] for i in bad}, {i: "" for i in bad}, title, model=model, source_lang=src_lang)
        final.update({i: done[i] for i in bad if done.get(i)})
        bad = untranslated(source, final)
    return bad


def merge_with_hardsub(video: Path, work: Path, src_path: Path) -> tuple[Path, bool]:
    """Kui videosse on põletatud inglise subtiitrid, liidab OCR-i lähte-SRT-ga (OCR eelistatud).
    Tagastab (lähte-SRT, kas allikas sisaldab hardsub'i). Tuvastamata hardsub'i korral muutmata."""
    import hardsub_ocr
    print("Kontrollin, kas pildis on põletatud subtiitrid (liitmiseks SRT-ga)...")
    if not hardsub_ocr.detect(video):
        return src_path, False
    print("Leidsin põletatud subtiitrid, liidan OCR-i ja SRT.")
    try:
        ocr = srt_utils.read_srt(hardsub_ocr.extract(video, work))
    except Exception as e:
        print(f"  Hoiatus: põletatud subtiitrite OCR ebaõnnestus ({type(e).__name__}: {e}), jätkan ainult SRT-ga.")
        return src_path, False
    base = srt_utils.strip_speaker_labels(srt_utils.read_srt(src_path))
    merged = srt_utils.merge_hardsub(base, ocr)
    out = work / f"{video.stem}.merged.en.srt"
    out.write_text(srt.compose(merged), encoding="utf-8")
    print(f"  Liidetud: OCR {len(ocr)} + SRT {len(base)} -> {len(merged)} repliiki.")
    return out, True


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
        hardsub = src_path.name.endswith(".hardsub.en.srt")
        if not (hardsub or whisper_only or args.source or src_path.name.endswith(".whisper.en.srt")):
            src_path, _ = merge_with_hardsub(video, work, src_path)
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
        partial = out.with_name(out.name.removesuffix(".srt") + ".partial.srt")
        bad = retranslate_missing(source, final, movie_title(video), args.model, src_lang)
        if bad:
            result = _apply(subs, final)
            srt_utils.write_srt(partial, result)
            raise SystemExit(f"Tõlkimata ridu {len(bad)}. {out.name} jäi kirjutamata, osaline tulemus: {partial}\n"
                             + describe_untranslated(source, final, bad))
        result = _apply(subs, final)
        srt_utils.write_srt(out, result)
        partial.unlink(missing_ok=True)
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
