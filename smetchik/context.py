"""Согласование и выбор между близкими вариантами по другим ячейкам документа."""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from .lexicon import agrees_with, is_known, morph

TOKEN = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)*")
MIN_LEN = 3
MAX_ABBR_LEN = 4
AMBIGUITY = 1.0  # минимальный отрыв в логарифмах вероятности
Reason = Literal["unit", "valve", "alphabet", "dictionary", "agreement", "phrase", "lemma"]


@dataclass(frozen=True, slots=True)
class Correction:
    """Координаты в исходной строке OCR, до любых исправлений. Отсутствующие оценки — None."""
    start: int
    end: int
    original: str
    replacement: str
    log_ratio: float | None
    margin: float | None  # отрыв от другой допустимой замены, может быть отрицательным у фразы
    reason: Reason


@dataclass(frozen=True, slots=True)
class Candidate:
    word: str
    log_ratio: float  # ln(P(вариант) / P(прочитано))


@dataclass(frozen=True, slots=True)
class Tie:
    start: int  # в строке после локальных исправлений
    source_start: int  # в исходной строке OCR
    word: str
    choices: tuple[Candidate, ...]
    known: bool


def margin(best: Candidate, choices: Sequence[Candidate]) -> float | None:
    other = [v.log_ratio for v in choices if v != best]
    return best.log_ratio - max(other) if other else None


@lru_cache(maxsize=8192)
def noun(word: str) -> bool:
    tags = {p.tag.POS for p in morph().parse(word)}
    return "NOUN" in tags and not tags.intersection({"ADJF", "PRTF"})


def adjectives(text: str, a: int, b: int, neighbours: list[tuple[int, int, str]]) -> list[str]:
    """Дефис, скобки, число или любой другой разделитель разрывают согласование."""
    return [word for x, y, word in neighbours
            if text[min(b, y):max(a, x)].isspace() and is_known(word)
            and any(p.tag.POS in {"ADJF", "PRTF"} for p in morph().parse(word))]


def compatible(word: str, modifiers: list[str]) -> bool:
    return all(agrees_with(word, adj) for adj in modifiers)


@lru_cache(maxsize=8192)
def _lemma(word: str) -> str:
    return morph().parse(word)[0].normal_form


def is_word(text: str, a: int, b: int, lowercase_only: bool = False) -> bool:
    """Защищаем сокращения, короткие части составных слов и фрагменты обозначений."""
    w = text[a:b]
    if len(w) < MIN_LEN or any(ch.isupper() for ch in w[1:]) or (lowercase_only and w[0].isupper()):
        return False
    if len(w) <= MAX_ABBR_LEN and text[b:b + 1] in (".", "-"):
        return False
    return not re.search(r"[\dA-Za-z]", text[a - 1:a] + text[b:b + 1])


def _windows(text: str, tokens: list[re.Match], i: int, uncertain: set[int]) -> Iterator[tuple[str, ...]]:
    """Окна с местом под слово i. Соседи должны быть однозначны и отделены пробелами."""
    for size in (3, 2):
        for j in range(max(0, i - size + 1), min(i + 1, len(tokens) - size + 1)):
            window = tokens[j:j + size]
            if any(m.start() in uncertain and m is not tokens[i] for m in window):
                continue
            if all(text[x.end():y.start()].isspace() for x, y in zip(window, window[1:])):
                yield tuple("" if m is tokens[i] else m[0].lower() for m in window)


class _Evidence:
    """Для каждой леммы и фразы храним номера ячеек, где чтение однозначно."""

    def __init__(self) -> None:
        self.lemmas: dict[str, set[int]] = defaultdict(set)
        self.phrases: dict[tuple[str, ...], set[int]] = defaultdict(set)

    def add(self, cell: int, word: str, windows: list[tuple[str, ...]]) -> None:
        if is_known(word):
            self.lemmas[_lemma(word)].add(cell)
        for window in windows:
            if not window[0]:  # индексируем каждую фразу один раз, с первого слова
                self.phrases[(word, *window[1:])].add(cell)

    def support(self, cell: int, word: str, windows: list[tuple[str, ...]]) -> tuple[int, int]:
        votes = {2: set(), 3: set()}
        for window in windows:
            phrase = tuple(w or word for w in window)
            votes[len(phrase)].update(self.phrases.get(phrase, ()))
        return len(votes[3] - {cell}), len(votes[2] - {cell})

    def decide(self, cell: int, tie: Tie, windows: list[tuple[str, ...]]) -> Correction | None:
        words = [tie.word.lower(), *(v.word.lower() for v in tie.choices)]
        votes = [self.support(cell, word, windows) for word in words]
        triple, pair = max(votes)
        if triple or pair >= (1 if tie.known else 2):
            reason = "phrase"
        elif tie.known:
            # Для словарного слова при почти равных P достаточно преимущества по лемме.
            votes = [(0, len(self.lemmas[_lemma(w)] - {cell})) for w in words]
            reason = "lemma"
        else:
            return None
        top = max(votes)
        if top == votes[0] or votes.count(top) != 1:
            return None
        chosen = tie.choices[votes.index(top) - 1]
        return Correction(tie.source_start, tie.source_start + len(tie.word), tie.word, chosen.word,
                          chosen.log_ratio, margin(chosen, tie.choices), reason)


def settle_ties(texts: list[str], ties: list[list[Tie]], *, groups: list[int] | None = None,
                corrections: list[list[Correction]] | None = None) -> list[str]:
    """Решаем по одному снимку документа. У строк одной ячейки общий номер в groups."""
    if groups is None:
        groups = list(range(len(texts)))
    if len(texts) != len(ties) or len(groups) != len(texts) or (
            corrections is not None and len(corrections) != len(texts)):
        raise ValueError("Для каждой строки нужны её варианты, журнал и номер ячейки")
    if not any(ties):
        return texts.copy()

    evidence = _Evidence()
    pending = []
    for line, (text, row, cell) in enumerate(zip(texts, ties, groups)):
        tokens = [m for m in TOKEN.finditer(text) if is_word(text, *m.span())]
        by_start = {t.start: t for t in row}
        uncertain = set(by_start)
        for i, m in enumerate(tokens):
            windows = list(_windows(text, tokens, i, uncertain))
            if m.start() in by_start:
                pending.append((line, by_start[m.start()], windows))
            else:
                evidence.add(cell, m[0].lower(), windows)

    out = texts.copy()
    for line, tie, windows in pending:
        change = evidence.decide(groups[line], tie, windows)
        if change is None:
            continue
        a, b = tie.start, tie.start + len(tie.word)
        if out[line][a:b] != tie.word or len(change.replacement) != b - a:
            raise ValueError("Замена не соответствует позиции спорного слова")
        out[line] = out[line][:a] + change.replacement + out[line][b:]
        if corrections is not None:
            corrections[line].append(change)
    return out
