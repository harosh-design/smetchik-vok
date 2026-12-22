"""Выбор чтения строки по вероятностям OCR и словарю русского языка.

Лучевой поиск предлагает варианты. Прямой проход CTC оценивает исходное слово и
кандидатов одинаково. Для неизвестных слов, согласования и марок действуют разные
пороги. Неоднозначные места сохраняются по координатам для проверки по документу.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from rapidfuzz.distance import Levenshtein

from .alphabet import fix_alphabet
from .context import (AMBIGUITY, TOKEN, Candidate, Correction, Reason, Tie,
                      adjectives, compatible, is_word, margin, noun, settle_ties)
from .ctc import LETTERS, Lattice, ctc_prob, dictionary_beam
from .lexicon import SIX, agrees_with, fix_six, is_known, is_known_part, with_case
from .marks import fix_valve_marks

__all__ = ["LETTERS", "Lattice", "ctc_prob", "read_line", "settle_ties", "variants", "Correction", "Tie"]

# Допуск для длинных слов растёт только при нескольких правках. Одна
# маловероятная замена часто «исправляет» опечатку самого документа.
MIN_COST_CAP = 6.0
COST_PER_LETTER = 0.75
MAX_EDITS = 4
AGREEMENT_COST_CAP = 3.0


@dataclass(frozen=True, slots=True)
class Variant(Candidate):
    replaces: int
    inserts: int
    deletes: int

    @property
    def edits(self) -> int:
        return self.replaces + self.inserts + self.deletes


def variants(lat: Lattice, a: int, b: int, prefix_part: bool) -> list[Variant]:
    """Ранжируем по полной вероятности CTC, без потери путей при отсечении луча."""
    word = lat.text[a:b].lower()
    blank, letters = lat.span(a, b)
    p0 = ctc_prob(blank, letters, word)
    if p0 <= 0:
        return []
    out = []
    for cand, _ in dictionary_beam(blank, letters, prefix_part):
        if cand == word or not is_known_part(cand, prefix_part):
            continue
        ops = [op.tag for op in Levenshtein.editops(word, cand)]
        if len(ops) > MAX_EDITS or ops.count("delete") > 1 or ("delete" in ops and "replace" not in ops):
            continue
        p = ctc_prob(blank, letters, cand)
        if p > 0:
            out.append(Variant(cand, math.log(p) - math.log(p0), ops.count("replace"),
                               ops.count("insert"), ops.count("delete")))
    return sorted(out, key=lambda v: -v.log_ratio)


def _unknown(candidates: list[Variant], length: int) -> list[Variant]:
    """Предпочитаем чтение без удаления букв. Не удаляем уверенно прочитанную букву отдельно."""
    cap = max(MIN_COST_CAP, COST_PER_LETTER * length)
    ok = [v for v in candidates if v.log_ratio >= -(MIN_COST_CAP if v.edits == 1 else cap)]
    return [v for v in ok if not v.deletes] or ok


@dataclass(slots=True)
class _Word:
    start: int
    end: int
    text: str
    single: bool
    settled: bool = False  # алфавит уже исправлен по словарю
    choices: tuple[Candidate, ...] = ()


def _choose(word: _Word, options: list[Variant], reason: Reason, log: list[Correction]) -> None:
    if not options:
        return
    best = options[0]
    gap = margin(best, options)
    if gap is not None and gap < AMBIGUITY:
        if reason == "dictionary" and word.single:
            word.choices = _close(word.text, options, best.log_ratio)
        return
    out = with_case(word.text, best.word)
    log.append(Correction(word.start, word.end, word.text, out, best.log_ratio, gap, reason))
    word.text = out


def _close(word: str, options: list[Variant], reference: float) -> tuple[Candidate, ...]:
    return tuple(Candidate(with_case(word, v.word), v.log_ratio) for v in options
                 if v.edits == v.replaces <= 2 and abs(reference - v.log_ratio) <= AMBIGUITY)


def _check_nouns(lat: Lattice, text: str, words: list[_Word], agreement: bool,
                 collect_ties: bool, log: list[Correction]) -> None:
    for i, w in enumerate(words):
        a, b = w.start, w.end
        if (not w.single or w.settled or w.text != text[a:b] or not is_word(text, a, b)
                or not is_known(w.text) or not noun(w.text)):
            continue
        neighbours = [(n.start, n.end, n.text) for n in words[max(0, i - 1):i + 2] if n is not w]
        modifiers = adjectives(text, a, b, neighbours)
        mismatch = agreement and bool(modifiers) and not any(agrees_with(w.text, adj) for adj in modifiers)
        if not mismatch and not (collect_ties and lat.wavers(a, b, AMBIGUITY)):
            continue
        options = [v for v in variants(lat, a, b, False)
                   if v.edits == v.replaces <= 2 and noun(v.word) and compatible(v.word, modifiers)]
        if mismatch:
            _choose(w, [v for v in options if v.log_ratio >= -AGREEMENT_COST_CAP], "agreement", log)
        else:
            w.choices = _close(w.text, options, 0.0)


def read_line(lat: Lattice, lowercase_only: bool = False, agreement: bool = True,
              ties: list[Tie] | None = None, corrections: list[Correction] | None = None) -> str:
    """Разбор строки. В графе марки проверяем только строчные слова и обозначения арматуры."""
    log = []
    text = fix_six(lat.text)
    for m in SIX.finditer(lat.text):
        log.append(Correction(m.start(), m.end(), m[0], "6", None, None, "unit"))
    done = []
    if lowercase_only:
        text = fix_valve_marks(lat, text, log)
    else:
        text, done = fix_alphabet(lat, text, log)
    words = []
    for m in TOKEN.finditer(text):
        a = m.start()
        parts = m[0].split("-")
        for i, part in enumerate(parts):
            b = a + len(part)
            prefix = i < len(parts) - 1
            w = _Word(a, b, part, len(parts) == 1, any(a < y and x < b for x, y in done))
            if not w.settled and is_word(text, a, b, lowercase_only) and not is_known_part(part, prefix):
                _choose(w, _unknown(variants(lat, a, b, prefix), b - a), "dictionary", log)
            words.append(w)
            a = b + 1
    if not lowercase_only and (agreement or ties is not None):
        _check_nouns(lat, text, words, agreement, ties is not None, log)

    pieces, last, shift = [], 0, 0
    for w in words:
        if w.choices and ties is not None and not lowercase_only:
            ties.append(Tie(w.start + shift, w.start, w.text, w.choices, is_known(w.text)))
        pieces.extend((text[last:w.start], w.text))
        shift += len(w.text) - (w.end - w.start)
        last = w.end
    if corrections is not None:
        corrections.extend(sorted(log, key=lambda c: c.start))
    return "".join(pieces) + text[last:]
