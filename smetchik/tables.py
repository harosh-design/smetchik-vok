"""Сетка таблицы по линиям, графы по шапке, распознавание ячеек.

Шаг 2: линии выделяются морфологией; графы таблицы — длинные вертикали, пересекающие шапку;
строки — горизонтали, идущие через большую часть ширины таблицы.
Шаг 3: каждая непустая ячейка режется на строки текста по проекции чернил, каждая строка
распознаётся отдельно (детектор на целом листе пропускает строки, поэтому его здесь нет).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from .classify import EXTRA_COLUMNS, HEADER_COLUMNS, header_norm, variant_score
from .context import Correction, Tie
from .decode import read_line
from .ocr import tesseract_digits
from .pages import Page, read_lattice, recognize
from .units import read_unit


# доли размеров листа и пороги в пикселях при 300 dpi
H_KERNEL_FRAC = 1 / 30  # минимальная длина горизонтального отрезка, доля ширины листа
V_KERNEL_FRAC = 1 / 40  # минимальная длина вертикального отрезка, доля высоты листа
MIN_SEPARATOR_FRAC = 0.15  # вертикаль-граница графы: длина не меньше доли высоты листа
MIN_ROW_LINE_FRAC = 0.6  # горизонталь-граница строки: перекрывает не меньше доли ширины таблицы
MERGE_PX = 12  # линии ближе этого считаем одной
MIN_ROW_PX = 25  # строки ниже этого — артефакт
CELL_INSET = 4  # отступ от линий внутрь ячейки
MIN_INK_PX = 40  # меньше чернил — ячейка пустая
MIN_TEXT_LINE_PX = 10  # строка текста ниже этого — шум
MIN_COMPONENT_PX = 6  # пятна меньше этого удаляем
# вертикальный штрих без текста в ячейке: шириной до STREAK_MAX_W px и выше 1,5 строки текста
# (или половины ячейки, если высота строки не известна); пятнышки рядом — меньше SPECK_PX
STREAK_MAX_W = 8
STREAK_MIN_LINES = 1.5
STREAK_MIN_CELL = 0.5
SPECK_PX = 3 * MIN_COMPONENT_PX
HEADER_FUZZ = 80
SPLIT_LINE_RATIO = 1.6  # полоса выше стольких типовых строк — это несколько слипшихся строк
SUP_EXTENT = 0.28  # верхний правый выступ (доля высоты строки), при котором есть верхний индекс
SUP_MARKERS = "$pрPРвВзЗ"  # так распознаватель передаёт верхний индекс сразу после «м»
SUP_CROP_WIDTHS = (0.4, 0.5, 0.65)  # ширина вырезки правого края, доли высоты строки
SUP_SCALES = (2, 3, 4)
SUP_EARLY_VOTES = 5  # столько голосов за одну цифру при ни одного за другую — решение принято

NUMERIC_ROLES = {"qty"}
# графы, где слова читаем по словарю (decode.py); в марке — только слова строчными
WORD_ROLES = {"name", "mark", "supplier", "note"}
CODE_ROLES = {"mark"}
SHORT_ROLES = {"qty", "unit", "num", "pos", "header"}  # графы, где один знак — нормальное значение
NUMERIC_CHARS = "0123456789,./-–"


@dataclass
class Reading:
    """Строка до обрезки пробелов. Все смещения в ней остаются локальными."""
    raw: str
    text: str
    ties: list[Tie] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)


@dataclass
class Cell:
    text: str = ""
    score: float = 0.0
    lines: list[tuple[str, float]] = field(default_factory=list)
    ink: int = 0
    sup: str = ""  # верхний индекс в единице измерения: "2" | "3" | ""
    indent: float = 0.0  # отступ первой строки текста от левой границы ячейки, доля ширины
    struck: list[str] = field(default_factory=list)  # зачёркнутые строки (в text не входят)
    readings: list[Reading] = field(default_factory=list)  # принятые строки текстовых граф


@dataclass
class Table:
    page: int
    kind: str
    xs: list[int]  # границы граф
    ys: list[int]  # границы строк
    roles: dict[str, int]  # роль графы → индекс
    header_rows: int  # сколько строк сверху занимает шапка
    cells: list[list[Cell]] = field(default_factory=list)

    def role_of(self, col: int) -> str | None:
        for role, c in self.roles.items():
            if c == col:
                return role
        return None


# ---------- линии ----------

def binarize(gray: np.ndarray) -> np.ndarray:
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 35, 15)


def line_masks(bw: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    H, W = bw.shape
    h = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (int(W * H_KERNEL_FRAC), 1)))
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(H * V_KERNEL_FRAC))))
    # закрываем разрывы в линиях от скана
    h = cv2.morphologyEx(h, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 1)))
    v = cv2.morphologyEx(v, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 25)))
    return h, v


def segments(mask: np.ndarray, vertical: bool) -> np.ndarray:
    """Отрезки линий: [[поперечная координата, начало, конец], ...]."""
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out = []
    for x, y, w, h, _ in stats[1:]:
        out.append([x + w / 2, y, y + h] if vertical else [y + h / 2, x, x + w])
    return np.array(out, dtype=np.float64).reshape(-1, 3)


def merge_positions(values, tol: float = MERGE_PX) -> list[int]:
    vals = sorted(values)
    groups: list[list[float]] = []
    for v in vals:
        if groups and v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [int(round(np.mean(g))) for g in groups]


# ---------- шапка ----------

def header_band(page: Page) -> tuple[float, float] | None:
    """Полоса шапки по строкам текста, совпавшим с наименованиями граф."""
    cols = HEADER_COLUMNS.get(page.kind)
    if not cols:
        return None
    variants = [header_norm(v) for vs in cols.values() for v in vs]
    hit = []
    for ln in page.lines:
        t = header_norm(ln.text)
        if any(variant_score(v, t) >= HEADER_FUZZ for v in variants):
            hit.append(ln)
    if not hit:
        return None
    # шапка — самая населённая полоса совпадений (на листе бывает и штамп с похожими словами)
    hit.sort(key=lambda ln: ln.cy)
    best: list = []
    for a in hit:
        band = [b for b in hit if abs(b.cy - a.cy) < 3 * (a.y1 - a.y0)]
        if len(band) > len(best):
            best = band
    return min(b.y0 for b in best), max(b.y1 for b in best)


def assign_roles(kind: str, header_texts: list[str]) -> dict[str, int]:
    """Роль графы по тексту её шапки: лучшая пара «роль — графа» без повторов."""
    cols = {**HEADER_COLUMNS[kind], **EXTRA_COLUMNS.get(kind, {})}
    scored = []
    for ci, text in enumerate(header_texts):
        t = header_norm(text)
        if not t:
            continue
        for role, variants in cols.items():
            s = max(variant_score(header_norm(v), t) for v in variants)
            if s >= HEADER_FUZZ:
                scored.append((s, role, ci))
    roles: dict[str, int] = {}
    used: set[int] = set()
    for s, role, ci in sorted(scored, key=lambda x: (-x[0], x[2])):
        if role not in roles and ci not in used:
            roles[role] = ci
            used.add(ci)
    return roles


# ---------- ячейки ----------

def ink_mask(bw: np.ndarray, hmask: np.ndarray, vmask: np.ndarray) -> np.ndarray:
    lines = cv2.dilate(cv2.bitwise_or(hmask, vmask), np.ones((5, 5), np.uint8))
    ink = cv2.bitwise_and(bw, cv2.bitwise_not(lines))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    small = stats[:, cv2.CC_STAT_AREA] < MIN_COMPONENT_PX
    small[0] = False
    ink[small[lab]] = 0
    return ink


def split_tall(proj: np.ndarray, y0: int, y1: int, line_h: float) -> list[tuple[int, int]]:
    """Делит полосу из нескольких слипшихся строк по минимумам проекции около ожидаемых границ."""
    h = y1 - y0 + 1
    if not line_h or h <= SPLIT_LINE_RATIO * line_h:
        return [(y0, y1)]
    n = max(2, int(round(h / line_h)))
    cuts = []
    for k in range(1, n):
        c = y0 + k * h / n
        lo, hi = int(c - 0.3 * line_h), int(c + 0.3 * line_h)
        cuts.append(lo + int(np.argmin(proj[lo:hi + 1])))
    bounds = [y0] + cuts + [y1]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


def text_bands(ink: np.ndarray, line_h: float = 0.0) -> list[tuple[int, int, int, int]]:
    """Строки текста в ячейке по горизонтальной проекции.

    Возвращает [(полоса, части)]: полоса (y0, y1, x0, x1) и, если она выше типовой строки,
    вариант её разбиения на части (иначе пустой список).
    """
    proj = (ink > 0).sum(axis=1)
    rows = np.flatnonzero(proj > 0)
    if len(rows) == 0:
        return []
    runs, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 3:
            runs.append((start, prev))
            start = r
        prev = r
    runs.append((start, prev))
    # индексы и надстрочные знаки (м², м³) — короткие прогоны вплотную к строке: присоединяем
    merged: list[list[int]] = []
    for y0, y1 in runs:
        if merged and (y1 - y0 < MIN_TEXT_LINE_PX or merged[-1][1] - merged[-1][0] < MIN_TEXT_LINE_PX) \
                and y0 - merged[-1][1] <= 12:
            merged[-1][1] = y1
        else:
            merged.append([y0, y1])
    out = []
    for my0, my1 in merged:
        parts = []
        for y0, y1 in split_tall(proj, my0, my1, line_h):
            cols = np.flatnonzero((ink[y0:y1 + 1] > 0).any(axis=0))
            if y1 - y0 >= MIN_TEXT_LINE_PX and len(cols):
                parts.append((y0, y1, int(cols[0]), int(cols[-1])))
        cols = np.flatnonzero((ink[my0:my1 + 1] > 0).any(axis=0))
        if my1 - my0 >= MIN_TEXT_LINE_PX and len(cols):
            out.append(((my0, my1, int(cols[0]), int(cols[-1])), parts if len(parts) > 1 else []))
    return out


SPLIT_ACCEPT_SCORE = 0.8  # полосу, прочитанную целиком с такой уверенностью, не делим
MIN_TEXT_SHARE = 0.6  # доля букв, цифр и пробелов в строке; меньше — мусор


def text_start(ink: np.ndarray, band: tuple[int, int, int, int]) -> int:
    """Левый край текста в полосе по знакам, а не по пятнам: мелкие компоненты не считаются."""
    y0, y1, x0, x1 = band
    b = ink[y0:y1 + 1]
    n, _, stats, _ = cv2.connectedComponentsWithStats(b, connectivity=8)
    h = y1 - y0 + 1
    xs = [x for x, y, w, hh, area in stats[1:] if hh >= 0.3 * h and area >= 3 * MIN_COMPONENT_PX]
    return int(min(xs)) if xs else x0


def is_noise(text: str, score: float, role: str | None) -> bool:
    """Пятна и обрывки линий: без букв и цифр, сплошные знаки или одиночный знак с низкой уверенностью."""
    core = "".join(ch for ch in text if ch.isalnum() or ch == "№")
    if not core:
        return True
    if role not in SHORT_ROLES:
        share = sum(ch.isalnum() or ch.isspace() or ch == "№" for ch in text) / len(text)
        if share < MIN_TEXT_SHARE or (len(core) == 1 and score < 0.6):
            return True
    return False


def superscript(clean: np.ndarray, ink: np.ndarray, band: tuple[int, int, int, int], text: str) -> str:
    """Верхний индекс ² или ³ после последнего знака строки (м², м³).

    Наличие — по геометрии: чернила в верхней части строки уходят правее, чем в нижней;
    либо распознаватель поставил на его место характерный знак. Цифру определяет голосование
    по вырезкам правого края (superscript_digit).
    """
    # индекс бывает только у отдельной «м» (м², м³, шт./м²), не у «км.тр» или «шт.»
    last = re.split(r"[/\\]", text)[-1]
    letters = re.sub(rf"[^a-zA-Zа-яА-ЯёЁ]", "", last)
    letters = re.sub(rf"[{SUP_MARKERS}]$", "", letters)
    if letters.lower() not in ("м", "m"):
        return ""
    digits = [ch for ch in last if ch in "23²³"]
    if digits:
        return {"²": "2", "³": "3"}.get(digits[-1], digits[-1])
    y0, y1, x0, x1 = band
    b = ink[y0:y1 + 1] > 0
    # высоту меряем по «телу» строки: хвосты, пятна и соседние строки не должны её раздувать
    by0, by1 = text_body(b)
    h = by1 - by0 + 1
    top = np.flatnonzero(b[by0:by0 + int(0.4 * h)].any(axis=0))
    bot = np.flatnonzero(b[by0 + int(0.6 * h):by1 + 1].any(axis=0))
    extent = (top[-1] - bot[-1]) / h if len(top) and len(bot) else 0.0
    marker = bool(re.search(rf"[мmMМ][{SUP_MARKERS}]", text))
    if extent < SUP_EXTENT and not marker:
        return ""
    # сверху — весь прогон (там сам индекс), снизу — тело строки (без хвостов)
    return superscript_digit(clean, (y0, y0 + by1, x0, x1))


def superscript_digit(clean: np.ndarray, band: tuple[int, int, int, int]) -> str:
    """Голосование по нескольким вырезкам правого края строки в разных масштабах.

    «2» распознаётся как «2»; «3» — как «3», «з» или «в». Если голосов нет ни за одну цифру,
    возвращается «?»: индекс есть, но какой — не прочитано (в ответ такая строка не пойдёт).
    """
    y0, y1, x0, x1 = band
    h = y1 - y0 + 1
    H, W = clean.shape
    votes = {"2": 0, "3": 0}
    for width in SUP_CROP_WIDTHS:
        for scale in SUP_SCALES:
            for upper in (False, True):
                bottom = y0 + int(0.6 * h) if upper else y1 + 4
                crop = clean[max(y0 - 3, 0):min(bottom, H), max(x1 - int(width * h), 0):min(x1 + 4, W)]
                if crop.size == 0:
                    continue
                crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                crop = cv2.copyMakeBorder(crop, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255)
                right, _ = recognize(crop)
                if "2" in right:
                    votes["2"] += 1
                elif any(ch in right for ch in "3зЗвВ"):
                    votes["3"] += 1
                # явный перевес — дальше не читаем
                if max(votes.values()) >= SUP_EARLY_VOTES and min(votes.values()) == 0:
                    return max(votes, key=votes.get)
    if votes["2"] == votes["3"]:
        return "?"
    return "2" if votes["2"] > votes["3"] else "3"


STRIKE_ROLES = {"qty"}  # где ищем зачёркнутые значения
STRIKE_MIN_WIDTH = 0.7  # штрих поперёк строки — не короче доли ширины текста
STRIKE_MIN_HEIGHTS = 2.0  # ... и не короче стольких высот строки (минус и тире короче)


def text_body(b: np.ndarray) -> tuple[int, int]:
    """«Тело» строки без хвостов запятых и индексов: ряды между 5% и 95% накопленных чернил.
    (Порог от максимума проекции не годится: у «4» или «7» один ряд — перекладина — забирает почти всё.)"""
    proj = b.sum(axis=1).astype(np.float64)
    if proj.sum() == 0:
        return 0, len(proj) - 1
    cum = np.cumsum(proj) / proj.sum()
    return int(np.searchsorted(cum, 0.05)), int(np.searchsorted(cum, 0.95))


def is_struck(bw: np.ndarray, band: tuple[int, int, int, int]) -> bool:
    """Строка зачёркнута: в средней части её высоты есть длинный горизонтальный штрих."""
    y0, y1, x0, x1 = band
    b = bw[y0:y1 + 1, x0:x1 + 1] > 0
    if b.size == 0:
        return False
    by0, by1 = text_body(b)
    h, w = by1 - by0 + 1, x1 - x0 + 1
    mid = b[by0 + int(0.3 * h): by0 + int(0.7 * h) + 1].astype(np.uint8)
    if mid.size == 0:
        return False
    mid = cv2.morphologyEx(mid, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 1)))
    need = max(STRIKE_MIN_WIDTH * w, STRIKE_MIN_HEIGHTS * h)
    for row in mid > 0:
        runs = np.diff(np.flatnonzero(np.diff(np.concatenate(([0], row.astype(np.int8), [0])))))[::2]
        if len(runs) and runs.max() >= need:
            return True
    return False


def only_vertical_streak(ink: np.ndarray, line_h: float) -> bool:
    """В ячейке только тонкий вертикальный штрих (след сканера, обрывок линии) и пятнышки.
    Штрих выше строки текста — это не буква: распознаватель читал бы его как «i» или «1»."""
    n, _, stats, _ = cv2.connectedComponentsWithStats((ink > 0).astype(np.uint8), connectivity=8)
    strokes = []
    for x, y, w, h, area in stats[1:]:
        if w <= STREAK_MAX_W and h >= w:
            strokes.append((x, y, w, h))
        elif area >= SPECK_PX:
            return False  # есть что-то кроме штриха — читаем как обычно
    if not strokes:
        return False
    x0 = min(x for x, _, _, _ in strokes)
    x1 = max(x + w for x, _, w, _ in strokes)
    y0 = min(y for _, y, _, _ in strokes)
    y1 = max(y + h for _, y, _, h in strokes)
    tall = STREAK_MIN_LINES * line_h if line_h else STREAK_MIN_CELL * ink.shape[0]
    return x1 - x0 <= STREAK_MAX_W and y1 - y0 >= tall


def read_cell(clean: np.ndarray, ink: np.ndarray, role: str | None, line_h: float = 0.0,
              bw: np.ndarray | None = None) -> Cell:
    cell = Cell(ink=int((ink > 0).sum()))
    if cell.ink < MIN_INK_PX:
        return cell
    if only_vertical_streak(ink, line_h):
        return Cell()
    H, W = clean.shape

    def read_band(band):
        y0, y1, x0, x1 = band
        pad = 6
        crop = clean[max(y0 - pad, 0):min(y1 + pad + 1, H), max(x0 - pad, 0):min(x1 + pad + 1, W)]
        crop = cv2.copyMakeBorder(crop, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=255)
        lat = read_lattice(crop)
        text, score, reading = lat.text, lat.score, None
        if role == "unit":
            text = read_unit(lat)
        elif role in WORD_ROLES:
            code = role in CODE_ROLES
            reading = Reading(lat.text, lat.text)
            text = read_line(lat, lowercase_only=code, agreement=not code,
                             ties=reading.ties if role == "name" else None, corrections=reading.corrections)
            reading.text = text
        if role in NUMERIC_ROLES and looks_numeric(text):
            text, score = unmerge_repeats(crop, ink[y0:y1 + 1, x0:x1 + 1], text, score)
        if role in NUMERIC_ROLES and not looks_numeric(text):
            alt = tesseract_digits(crop, NUMERIC_CHARS)
            if looks_numeric(alt):
                text, score = alt, 0.5
        return band, text.strip(), score, reading

    bands = text_bands(ink, line_h)
    if bands:
        cell.indent = text_start(ink, bands[0][0]) / max(ink.shape[1], 1)
    for band, parts in bands:
        reads = [read_band(band)]
        # высокая полоса, прочитанная неуверенно, — пробуем как несколько строк
        if parts and reads[0][2] < SPLIT_ACCEPT_SCORE:
            split = [read_band(p) for p in parts]
            kept = [r for r in split if r[1] and not is_noise(r[1], r[2], role)]
            if kept and np.mean([r[2] for r in kept]) > reads[0][2]:
                reads = kept
        for b, text, score, reading in reads:
            if not text or is_noise(text, score, role):
                continue
            if role in STRIKE_ROLES and bw is not None and is_struck(bw, b):
                cell.struck.append(text)  # зачёркнутое значение не используем
                continue
            cell.lines.append((text, score))
            if reading is not None:
                cell.readings.append(reading)
            if role == "unit" and not cell.sup:
                cell.sup = superscript(clean, ink, b, text)
    cell.text = "\n".join(t for t, _ in cell.lines)
    cell.score = min((s for _, s in cell.lines), default=0.0)
    return cell


STRETCH = 2.0  # во столько раз растягиваем строку по ширине при повторном чтении
TALL_STROKE = 0.5  # штрих выше этой доли строки — цифра или «/», а не запятая, точка или тире


def tall_strokes(ink: np.ndarray) -> int:
    """Число отдельных высоких штрихов в строке: цифры и косые черты."""
    _, _, stats, _ = cv2.connectedComponentsWithStats((ink > 0).astype(np.uint8), connectivity=8)
    return int(sum(h >= TALL_STROKE * ink.shape[0] for h in stats[1:, cv2.CC_STAT_HEIGHT]))


def _tall_chars(text: str) -> int:
    return sum(ch.isdigit() or ch == "/" for ch in text)


def unmerge_repeats(crop: np.ndarray, ink: np.ndarray, text: str, score: float) -> tuple[str, float]:
    """Одинаковые узкие цифры рядом («11» тонким рукописным шрифтом) попадают в соседние кадры
    распознавателя, и CTC сливает их в одну. Если отдельных высоких штрихов больше, чем прочитано
    цифр и «/», читаем строку, растянутую по ширине: между знаками появляются пустые кадры.
    Новое чтение берём, только если в нём ровно столько цифр и «/», сколько штрихов."""
    strokes = tall_strokes(ink)
    if strokes <= _tall_chars(text):
        return text, score
    lat = read_lattice(cv2.resize(crop, None, fx=STRETCH, fy=1.0, interpolation=cv2.INTER_CUBIC))
    if looks_numeric(lat.text) and _tall_chars(lat.text) == strokes:
        return lat.text, lat.score
    return text, score


def looks_numeric(text: str) -> bool:
    t = clean_numeric(text)
    return bool(t) and all(ch in NUMERIC_CHARS for ch in t) and any(ch.isdigit() for ch in t)


# цифровые двойники букв в графе количества
DIGIT_LOOKALIKES = str.maketrans({"O": "0", "o": "0", "О": "0", "о": "0", "l": "1", "I": "1", "|": "1",
                                  "З": "3", "з": "3", "б": "6", "S": "5", " ": ""})


def clean_numeric(text: str) -> str:
    # точка или запятая по краям («4.», «,5») — следы пятен, а не часть числа
    return text.strip().translate(DIGIT_LOOKALIKES).strip(".,")


# ---------- сборка таблицы ----------

def find_table(page: Page, min_roles: int = 0, watch=None) -> Table | None:
    """Таблица листа. С min_roles — только если по ячейкам шапки опознано не меньше стольких граф
    формы (тогда тело таблицы не читается зря). watch(событие) — для интерфейса: найденная сетка
    и каждая строка сразу после чтения; на результат не влияет."""
    band = header_band(page)
    if band is None:
        return None
    gray = page.image
    H, W = gray.shape
    bw = binarize(gray)
    hmask, vmask = line_masks(bw)
    hy0, hy1 = band
    hc = (hy0 + hy1) / 2

    vs = segments(vmask, vertical=True)
    vs = vs[(vs[:, 2] - vs[:, 1] >= H * MIN_SEPARATOR_FRAC) & (vs[:, 1] <= hc) & (vs[:, 2] >= hc)]
    if len(vs) < 3:
        return None
    xs = merge_positions(vs[:, 0])
    # низ таблицы — там, где кончаются внутренние вертикали (ниже — штамп)
    inner = [s for s in vs if xs[0] + MERGE_PX < s[0] < xs[-1] - MERGE_PX] or list(vs)
    top = float(np.median([s[1] for s in inner]))
    bottom = float(np.median([s[2] for s in inner]))
    width = xs[-1] - xs[0]

    hs = segments(hmask, vertical=False)
    overlap = np.minimum(hs[:, 2], xs[-1]) - np.maximum(hs[:, 1], xs[0])
    hs = hs[(overlap >= width * MIN_ROW_LINE_FRAC) & (hs[:, 0] >= top - MERGE_PX) & (hs[:, 0] <= bottom + MERGE_PX)]
    ys = merge_positions(list(hs[:, 0]) + [top, bottom])
    ys = [y for i, y in enumerate(ys) if i == 0 or y - ys[i - 1] >= MIN_ROW_PX]

    # шапка: строки сетки, пересекающие полосу шапки
    header_rows = 0
    for i in range(len(ys) - 1):
        if ys[i] < hy1:
            header_rows = i + 1

    table = Table(page=page.number, kind=page.kind, xs=xs, ys=ys, roles={}, header_rows=header_rows)

    ink = ink_mask(bw, hmask, vmask)
    # для поиска зачёркиваний убираем только линии самой сетки: штрих поперёк числа должен остаться
    grid = np.zeros_like(bw)
    for y in ys:
        cv2.line(grid, (xs[0], y), (xs[-1], y), 255, 11)
    for x in xs:
        cv2.line(grid, (x, ys[0]), (x, ys[-1]), 255, 11)
    strike_bw = cv2.bitwise_and(bw, cv2.bitwise_not(grid))
    clean = gray.copy()
    clean[cv2.dilate(cv2.bitwise_or(hmask, vmask), np.ones((5, 5), np.uint8)) > 0] = 255

    def box(r: int, c: int) -> tuple[int, int, int, int]:
        return ys[r] + CELL_INSET, ys[r + 1] - CELL_INSET, xs[c] + CELL_INSET, xs[c + 1] - CELL_INSET

    # типовая высота строки текста — медиана полос по всем ячейкам (нужна, чтобы делить слипшиеся)
    heights = []
    for r in range(len(ys) - 1):
        for c in range(len(xs) - 1):
            y0, y1, x0, x1 = box(r, c)
            if y1 > y0 and x1 > x0:
                heights += [b[1] - b[0] + 1 for b, _ in text_bands(ink[y0:y1, x0:x1])]
    line_h = float(np.median(heights)) if heights else 0.0

    def cell_at(r: int, c: int, role: str | None) -> Cell:
        y0, y1, x0, x1 = box(r, c)
        if y1 <= y0 or x1 <= x0:
            return Cell()
        return read_cell(clean[y0:y1, x0:x1], ink[y0:y1, x0:x1], role, line_h, strike_bw[y0:y1, x0:x1])

    # шапку читаем первой: по ней назначаются роли граф
    header_cells = [[cell_at(r, c, "header") for c in range(len(xs) - 1)] for r in range(header_rows)]
    header_texts = [" ".join(header_cells[r][c].text for r in range(header_rows)).replace("\n", " ")
                    for c in range(len(xs) - 1)]
    table.roles = assign_roles(page.kind, header_texts)
    if len(set(table.roles) & set(HEADER_COLUMNS[page.kind])) < min_roles:
        return None
    if watch:
        watch({"t": "table", "page": page.number, "kind": page.kind, "xs": xs, "ys": ys, "header": header_rows,
               "roles": dict(table.roles)})
    table.cells = header_cells
    for r in range(header_rows, len(ys) - 1):
        row = [cell_at(r, c, table.role_of(c)) for c in range(len(xs) - 1)]
        table.cells.append(row)
        if watch:
            watch({"t": "row", "page": page.number, "row": r, "cells": {f: row[c] for f, c in table.roles.items()}})
    return table
