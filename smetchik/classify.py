"""Тип листа по шапке таблицы: ведомость объёмов работ (vor), спецификация (spec) или прочее.

Смотрим не на заголовки (они встречаются и в ведомости листов на титуле), а на набор
наименований граф: у каждой формы он свой.
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from .pages import Page
from .units import UNIT_LATIN, UPPER_TWINS

# графы шапки; у каждой — варианты написания
HEADER_COLUMNS = {
    "vor": {
        "name": ["наименование работ"],
        "unit": ["ед изм", "единица измерения"],
        "qty": ["кол во", "количество", "кол"],
        "note": ["прим", "примечание"],
        "num": ["№ п п", "пп п п", "по п п", "поп п п"],
    },
    "spec": {
        "pos": ["поз", "позиция"],
        "name": ["наименование и техническая характеристика"],
        "mark": ["тип марка оборудования", "обозначение документа", "опросного листа"],
        "code": ["код продукции", "код оборудования"],
        "supplier": ["поставщик", "завод изготовитель"],
        "unit": ["единица измерения", "ед изм"],
        "qty": ["количество", "кол во", "кол"],
        "mass": ["масса единицы", "масса ед кг"],
    },
}
# графы, которые читаем, но по которым не определяем тип листа (есть и в других формах)
EXTRA_COLUMNS = {
    "spec": {"note": ["примечание", "прим"]},
}
MIN_COLUMNS = 3
FUZZ = 85


# латинские, греческие и цифровые двойники кириллицы, как их выдаёт OCR на курсиве и рукописи
# (только для сравнения шапок). Прописные заменяются до перевода в строчные: «Δ» — это «Д»,
# а строчная «δ» — курсивная «б»
UPPER_HOMOGLYPHS = str.maketrans({k: v.upper() for k, v in UPPER_TWINS.items() if not k.isascii()})
HOMOGLYPHS = str.maketrans({**UNIT_LATIN, "m": "м", "3": "з", "0": "о", "6": "б"})


def norm(text: str) -> str:
    t = text.lower().replace("ё", "е")
    t = re.sub(r"[^0-9a-zа-я№]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def header_norm(text: str) -> str:
    return norm(text.translate(UPPER_HOMOGLYPHS).lower().translate(HOMOGLYPHS))


def stacked_texts(page: Page) -> list[str]:
    """Тексты строк и пары «строка + строка под ней» (наименование графы часто в две строки)."""
    lines = page.lines
    out = [ln.text for ln in lines]
    for a in lines:
        h = a.y1 - a.y0
        for b in lines:
            below = b.cy > a.cy and b.y0 - a.y1 < h  # следующая строка, без большого зазора
            if b is a or not below:
                continue
            overlap = min(a.x1, b.x1) - max(a.x0, b.x0)
            if overlap > 0.5 * min(a.x1 - a.x0, b.x1 - b.x0):
                out.append(f"{a.text} {b.text}")
    return out


SHORT_VARIANT = 6  # короткие варианты («поз», «№ п п») сравниваем целиком, иначе ловят что угодно


def variant_score(variant: str, text: str) -> float:
    """Похожесть нормализованного текста на вариант наименования графы, 0..100."""
    if not text or len(text) < len(variant) * 0.6:
        return 0.0
    if len(variant) <= SHORT_VARIANT:
        return float(fuzz.ratio(variant, text)) if len(text) <= 2 * len(variant) + 2 else 0.0
    return float(fuzz.partial_ratio(variant, text))


def column_hits(texts: list[str], columns: dict[str, list[str]]) -> dict[str, str]:
    """Какие графы найдены среди строк текста: {графа: строка}."""
    hits = {}
    normed = [header_norm(t) for t in texts]
    columns = {c: [header_norm(v) for v in vs] for c, vs in columns.items()}
    for col, variants in columns.items():
        for t in normed:
            if any(variant_score(v, t) >= FUZZ for v in variants):
                hits[col] = t
                break
    return hits


def _best(page: Page) -> tuple[str, int]:
    texts = stacked_texts(page)
    scores = {kind: column_hits(texts, cols) for kind, cols in HEADER_COLUMNS.items()}
    best = max(scores, key=lambda k: len(scores[k]))
    return best, len(scores[best])


def classify(page: Page) -> str:
    best, hits = _best(page)
    page.kind = best if hits >= MIN_COLUMNS else "other"
    return page.kind


def near_kind(page: Page) -> str | None:
    """Тип, которому не хватило одной графы. Детектор на целом листе пропускает тонкие и
    рукописные надписи шапки; такой лист проверяем по ячейкам шапки (tables.find_table)."""
    best, hits = _best(page)
    return best if hits == MIN_COLUMNS - 1 else None
