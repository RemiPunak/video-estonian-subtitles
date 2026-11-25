"""DeepL tõlge partiidena: iga subtiiter on XML-tagis, nii et DeepL näeb lauseid tervikuna."""
from __future__ import annotations

import html
import os
import re

import deepl

BATCH = 40
CONTEXT_LINES = 8
_SEG_RE = re.compile(r'<c id="(\d+)">(.*?)</c>', re.DOTALL)


def _translator() -> deepl.Translator:
    key = os.environ.get("DEEPL_API_KEY")
    if not key:
        raise SystemExit("DEEPL_API_KEY keskkonnamuutuja puudub.")
    return deepl.Translator(key)


def _remaining(tr: deepl.Translator) -> int | None:
    """Järelejäänud märke kvoodis (None = piirang puudub / pole teada)."""
    usage = tr.get_usage()
    if usage.character.valid and usage.character.limit is not None:
        return max(0, usage.character.limit - usage.character.count)
    return None


def translate(texts: dict[int, str], source_lang: str = "EN") -> dict[int, str]:
    """texts: {id: võõrkeelne tekst} -> {id: eestikeelne tekst}."""
    tr = _translator()
    ids = list(texts)
    result: dict[int, str] = {}
    budget = _remaining(tr)
    for start in range(0, len(ids), BATCH):
        chunk = ids[start : start + BATCH]
        need = sum(len(texts[i]) for i in chunk)
        if budget is not None and need > budget:
            print("  DeepL quota exhausted, falling back to Claude")
            break
        prev = ids[max(0, start - CONTEXT_LINES) : start]
        context = " ".join(texts[i] for i in prev) or None
        xml_context = html.escape(context, quote=False) if context else None  # tag_handling=xml parsib ka konteksti
        xml = "".join(f'<c id="{i}">{html.escape(texts[i], quote=False)}</c>' for i in chunk)
        try:
            res = tr.translate_text(
                xml, source_lang=source_lang, target_lang="ET", tag_handling="xml",
                context=xml_context, preserve_formatting=True,
                outline_detection=False, split_sentences="nonewlines",
            )
            got = {int(m.group(1)): html.unescape(m.group(2)).strip() for m in _SEG_RE.finditer(res.text)}
            missing = [i for i in chunk if not got.get(i)]
            for i in missing:  # DeepL liitis või kaotas tagi: tõlgime selle rea eraldi
                got[i] = tr.translate_text(texts[i], source_lang=source_lang, target_lang="ET", context=context).text
        except deepl.QuotaExceededException:
            print("  DeepL quota exhausted, falling back to Claude")
            break
        if budget is not None:
            budget -= need
        result.update({i: got[i] for i in chunk})
        print(f"  DeepL: {min(start + BATCH, len(ids))}/{len(ids)}" + (f" ({len(missing)} eraldi)" if missing else ""))
    try:
        usage = tr.get_usage()
        if usage.character.valid:
            print(f"  DeepL kvoot: {usage.character.count:,} / {usage.character.limit:,} märki")
    except deepl.QuotaExceededException:
        pass
    return result  # kvoodi lõppemisel osaline: puuduvad id-d tõlgib Claude
