"""Русские слова, прочитанные в курсиве латиницей, и латинские — кириллицей (без OCR)."""
import numpy as np
import pytest

from smetchik.alphabet import fix_alphabet
from smetchik.classify import HEADER_COLUMNS, column_hits
from smetchik.ctc import LETTERS, Lattice

CHARS = ["blank", *LETTERS, *LETTERS.upper(), *"abcdefghijklmnopqrstuvwxyz", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ",
         *" .,-()/0123456789іІ"]


def lattice(text: str, alts: dict | None = None) -> Lattice:
    """По кадру на символ и пустой кадр после каждого; alts: {позиция: {буква: вероятность}}."""
    rows = []
    for i, ch in enumerate(text):
        extra = (alts or {}).get(i, {})
        for dist in ({ch: 1 - sum(extra.values()), **extra}, {"blank": 1.0}):
            row = np.full(len(CHARS), 1e-4)
            for c, p in dist.items():
                row[CHARS.index(c)] = p
            rows.append(row / row.sum())
    return Lattice(np.array(rows, dtype=np.float32), CHARS)


def fix(text: str, alts: dict | None = None) -> str:
    lat, log = lattice(text, alts), []
    out, spans = fix_alphabet(lat, text, log)
    assert len(out) == len(text) and len(log) == len(spans)
    assert all(c.reason == "alphabet" and text[c.start:c.end] == c.original for c in log)
    return out


@pytest.mark.parametrize("text, want", [
    ("вumaя", "витая"),
    ("uз", "из"),
    ("Kaбeль", "Кабель"),
    ("NІКО", "NIKO"),
    ("2,6k2", "2,6кг"),
    ("8 d5", "8 дБ"),
    ("do 10", "до 10"),
    ("om 5", "от 5"),
    ("о,5м", "0,5м"),
    ("6олокна", "волокна"),
    ("10Гбum", "10Гбит"),
])
def test_alphabet_is_restored(text, want):
    assert fix(text) == want


@pytest.mark.parametrize("text", ["Кабель силовой", "PoE", "Tape", "Direct Cable", "1000dpi", "HFLTx", "Т568А", "3anac"])
def test_right_words_are_left(text):
    assert fix(text) == text


def test_pure_latin_word_needs_support_from_the_model():
    # слово из одних латинских букв русским делает только вероятность русских букв
    word = "kommymamop"
    alike = dict(enumerate("коммутатор"))
    assert fix(word, {i: {c: 0.2} for i, c in alike.items()}) == "коммутатор"
    assert fix(word) == word


def test_multiplication_sign_before_latin_code():
    assert fix("2хRJ45") == "2хRJ45"


def test_short_quantity_header():
    for kind in ("vor", "spec"):
        assert "qty" in column_hits(["Наименование", "Ед. изм.", "Кол."], HEADER_COLUMNS[kind])
        assert "qty" not in column_hits(["Наименование", "Колодец"], HEADER_COLUMNS[kind])
