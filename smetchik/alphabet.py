"""Алфавит слова: русское слово, прочитанное латиницей, и латинское — кириллицей.

В чертёжном курсиве (ГОСТ 2.304) «т» выглядит как m, «и» — как u, «п» — как n, «в» — как b, и
распознаватель пишет «kommymamop», «muпа», «Stапдагт». Буквы читаем заново, выбирая у модели лучшую
в пределах одного алфавита. Русским слово становится, только если каждый чужой знак похож на букву
кириллицы и получилось слово из словаря; латинским — если в нём есть буква, у которой в кириллице
похожей нет. Длина строки не меняется: координаты кадров остаются верными.
"""
from __future__ import annotations

import itertools
import math
import re

from .context import Correction
from .ctc import LETTERS, Lattice
from .lexicon import is_known

LATIN = "abcdefghijklmnopqrstuvwxyz"
# знак → буквы кириллицы того же начертания: в любом шрифте, только в курсиве, цифры
SAME = {**dict(zip("aceopxykht", "асеорхукнт")), **dict(zip("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))}
ITALIC = {"b": "вьб", "d": "д", "g": "дг", "m": "тм", "n": "пн", "r": "г", "u": "ип", "z": "г"}
DIGIT = {"0": "о", "3": "зэ", "6": "вб"}
# обратно: буква кириллицы → похожие латинские (так читаются N и I; «І» в русском тексте — всегда I)
TO_LATIN = {"И": "NI", "І": "I", "і": "i"}
for _latin, _cyrillic in [*SAME.items(), *ITALIC.items()]:
    for _ch in _cyrillic:
        TO_LATIN[_ch] = TO_LATIN.get(_ch, "") + _latin
LATIN_ONLY = set("fijlqsvwDFGIJLNQRSUVWZіІ")

WORD = re.compile(r"[A-Za-zА-Яа-яЁёІі]+(?:[036][A-Za-zА-Яа-яЁёІі]+)*|(?<![\d.,])6[a-zа-яё]{3,}")
AFTER_DIGIT = re.compile(r"(?<![\d.,])[03]$")  # одиночные 0 и 3 вплотную к слову: число это или буква, не решаем
SHAPE = re.compile(r"[a-zа-яёі6][a-zа-яёі036]*|[A-ZА-ЯЁІ][a-zа-яёі036]*|[A-ZА-ЯЁІ]+")  # регистр обычного слова
MAX_READINGS = 1024
PURE_LATIN_MIN = 4  # короче — может быть настоящим латинским словом
PURE_LATIN_COST = -5.0  # средний логарифм вероятности русских букв; у настоящей латиницы он ниже
SI_PREFIX = re.compile(r"^[кмгт](?=(?:бит|байт|гц|вт|ом|па)$)")

# единицы сразу после числа внутри наименования («2,6k2» → «2,6кг», «8 d5» → «8 дБ»)
UNIT = re.compile(r"(?<=\d)(?<![A-Za-zА-Яа-яЁё]\d) ?([A-Za-zА-Яа-яЁё]{1,3}[25]?)(?![A-Za-zА-Яа-яЁё\d])")
UNITS = {"м", "мм", "см", "км", "мкм", "кг", "гр", "дБ", "Вт", "кВт"}
UNIT_DIGIT = {"2": "г", "5": "Б"}
# «от 5», «до 10»: два знака — слишком мало для словаря, но перед числом это предлог
PREPOSITION = re.compile(r"(?<![A-Za-zА-Яа-яЁё])(do|dо|дo|om|оm|oт)(?= \d)")
ZERO = re.compile(r"(?<![A-Za-zА-Яа-яЁё\d.,])[oOоО](?=,\d)")  # «о,5м» → «0,5м»


def _cyr(ch: str) -> bool:
    return ch.lower() in LETTERS or ch in "іІ"


def _logp(lat: Lattice, i: int, letters: str) -> float:
    """Логарифм вероятности лучшей из букв на кадрах i-го знака."""
    ids = [lat.index[c] for c in letters if c in lat.index]
    if not ids:
        return math.log(1e-9)
    return math.log(max(float(lat.probs[lat.first[i]:lat.last[i] + 1][:, ids].max()), 1e-9))


def _known(word: str) -> bool:
    low = word.lower()
    return is_known(low) or bool(SI_PREFIX.match(low))


def russian(lat: Lattice, a: int, b: int) -> tuple[str, float] | None:
    """Слово словаря из букв того же начертания: (слово, средний логарифм вероятности)."""
    word = lat.text[a:b]
    if not SHAPE.fullmatch(word):
        return None
    options = []
    for ch in word:
        if _cyr(ch) and ch not in "іІ":
            options.append(ch.lower())
        elif alike := (SAME.get(ch, "") + ITALIC.get(ch, "") + DIGIT.get(ch, "")).lower():
            options.append(alike)
        else:
            return None
    if math.prod(map(len, options)) > MAX_READINGS:
        return None
    best = None
    for combo in itertools.product(*options):
        if not _known("".join(combo)):
            continue
        score = sum(_logp(lat, a + i, c + c.upper()) for i, c in enumerate(combo)) / len(combo)
        if best is None or score > best[1]:
            best = "".join(combo), score
    if best is None:
        return None
    pure = not any(_cyr(ch) for ch in word)
    if pure and (len(word) < PURE_LATIN_MIN or best[1] < PURE_LATIN_COST or word[1:].isupper()
                 or not any(ch in ITALIC or ch in DIGIT for ch in word)):
        return None  # «PoE», «Tape»: латиница без признаков курсива
    return "".join(n.upper() if s.isupper() else n for s, n in zip(word, best[0])), best[1]


def latin(lat: Lattice, a: int, b: int) -> str | None:
    """Латинское слово: в нём есть буква без двойника в кириллице, у остальных двойники есть."""
    word = lat.text[a:b]
    if (not any(ch in LATIN_ONLY for ch in word) or any(ch.isdigit() for ch in word)
            or any(_cyr(ch) and ch not in TO_LATIN for ch in word)
            or len(word) < 3 and not word.isupper()):
        return None
    out = []
    for i, ch in enumerate(word):
        out.append(max(TO_LATIN[ch], key=lambda c: _logp(lat, a + i, c)) if _cyr(ch) else ch)
    new = "".join(out)
    # «кRоNе»: у к, о, х прописная отличается только размером
    solid = [ch for ch in word if ch in LATIN_ONLY]
    if len(solid) >= 2 and all(ch.isupper() or _cyr(ch) for ch in word):
        new = new.upper()
    return new


def _greedy_russian(lat: Lattice, a: int, b: int) -> bool:
    """Русское слово, где распознаватель ошибся буквой («Gрунт»): лучшие буквы кириллицы дают слово
    из словаря и вероятнее латинских."""
    word = lat.text[a:b]
    if len(word) < 4 or not SHAPE.fullmatch(word):
        return False
    cyr = [max(((_logp(lat, i, c + c.upper()), c) for c in LETTERS)) for i in range(a, b)]
    lt = sum(_logp(lat, i, LATIN + LATIN.upper()) for i in range(a, b))
    return sum(p for p, _ in cyr) > lt and is_known("".join(c for _, c in cyr))


def fix_alphabet(lat: Lattice, text: str, log: list[Correction]) -> tuple[str, list[tuple[int, int]]]:
    """Строка с исправленным алфавитом и места исправлений (их не проверяем второй раз)."""
    done: list[tuple[int, int]] = []

    def put(a: int, b: int, new: str, score: float | None = None) -> None:
        nonlocal text
        if new != text[a:b]:
            log.append(Correction(a, b, lat.text[a:b], new, score, None, "alphabet"))
            text = text[:a] + new + text[b:]
            done.append((a, b))

    for m in UNIT.finditer(lat.text):
        a, b = m.span(1)
        if all(_cyr(ch) for ch in m[1]):
            continue
        options = [ch if _cyr(ch) else SAME.get(ch, "") + ITALIC.get(ch, "") + UNIT_DIGIT.get(ch, "") for ch in m[1]]
        unit = next((u for u in map("".join, itertools.product(*options)) if u in UNITS), None)
        if unit:
            put(a, b, unit)
    for m in PREPOSITION.finditer(lat.text):
        put(*m.span(), "до" if m[0][0] in "dд" else "от")
    for m in ZERO.finditer(lat.text):
        put(*m.span(), "0")
    for m in WORD.finditer(lat.text):
        a, b = m.span()
        if text[a - 1:a].isdigit() and text[a] in "xх" and text[a + 1:a + 2].isupper():
            a += 1  # «2хRJ45»: знак умножения, а не буква слова
        word = lat.text[a:b]
        if (all(_cyr(ch) and ch not in "іІ" for ch in word) or any(a < y and x < b for x, y in done)
                or AFTER_DIGIT.search(lat.text[:a])):
            continue
        found = russian(lat, a, b)
        if found:
            put(a, b, *found)
        elif any(map(_cyr, word)) and not _greedy_russian(lat, a, b) and (new := latin(lat, a, b)):
            put(a, b, new)
    return text, done
