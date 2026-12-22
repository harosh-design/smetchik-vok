"""Книга Excel: состав листов, числа числами, распознанный текст — всегда текстом."""
import io

from openpyxl import load_workbook

from smetchik.export import to_xlsx


def _book(**result):
    return load_workbook(io.BytesIO(to_xlsx({"materials": [], "works": [], "checks": [], "report": [], **result})))


def _rows(ws):
    return [[c.value for c in row] for row in ws.iter_rows()]


def test_materials_and_works_always_have_sheets_with_headers():
    book = _book()
    assert book.sheetnames == ["Материалы", "Работы"]
    assert _rows(book["Материалы"]) == [["Лист", "Поз.", "Наименование", "Марка", "Ед.", "Кол-во"]]
    assert _rows(book["Работы"]) == [["Лист", "Наименование работы", "Ед.", "Кол-во"]]


def test_values_keep_types_and_service_fields_stay_out():
    book = _book(works=[{"page": 5, "name": "Монтаж", "unit": "м", "qty": 5.12, "_rows": [1, 1], "_split": "x"}])
    ws = book["Работы"]
    assert _rows(ws)[1] == [5, "Монтаж", "м", 5.12]
    assert ws["D2"].data_type == "n" and ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:D2"


def test_extra_columns_appear_only_when_filled_and_mass_is_numeric():
    book = _book(materials=[{"page": 1, "name": "А", "unit": "шт", "qty": 1, "mass": "0,15", "code": ""},
                            {"page": 1, "name": "Б", "unit": "шт", "qty": 2, "mass": "—", "code": ""}])
    rows = _rows(book["Материалы"])
    assert rows[0][6:] == ["Масса ед."]
    assert [r[6] for r in rows[1:]] == [0.15, "—"]


def test_ocr_text_is_never_a_formula_and_control_chars_are_dropped():
    ws = _book(works=[{"page": 1, "name": "=1+1", "unit": "м\x0b", "qty": 1}])["Работы"]
    assert (ws["B2"].data_type, ws["B2"].value) == ("s", "=1+1")
    assert ws["C2"].value == "м"


def test_checks_are_sorted_by_status_with_all_sheets_listed():
    def check(status, title, table, drawing):
        return {"type": "spec-vor", "status": status, "title": title, "detail": "…",
                "table": [{"page": n} for n in table], "drawing": [{"page": n} for n in drawing]}

    book = _book(checks=[check("ok", "А", [4], []), check("differs", "Б", [4, 2, 4], [1])],
                 report=[{"page": 3, "row": 7, "problem": "не прочитано", "text": "???"}])
    assert book.sheetnames == ["Материалы", "Работы", "Сверка", "Не прочитано"]
    assert [(r[0], r[2], r[4]) for r in _rows(book["Сверка"])[1:]] == [("Расходится", "Б", "1, 2, 4"), ("Сходится", "А", "4")]
    assert _rows(book["Не прочитано"])[1] == [3, "не прочитано", "???"]
