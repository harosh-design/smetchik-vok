"""Результат разбора → книга Excel: материалы, работы, сверка, непрочитанное — по листу на каждое."""
from __future__ import annotations

import io
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

STATUS = {"differs": "Расходится", "missing": "Нет пары", "close": "В пределах запаса", "ok": "Сходится"}
CHECK_KIND = {"spec-vor": "Спецификация и ведомость", "drawing-length": "Длина на чертеже",
              "drawing-total": "Сумма длин листа", "drawing-count": "Число на чертежах",
              "drawing-mark": "Марка на чертеже", "drawing-only": "Только на чертеже"}

# графа: (заголовок, поле строки, ширина в знаках)
MATERIALS = [("Лист", "page", 7), ("Поз.", "pos", 8), ("Наименование", "name", 60), ("Марка", "mark", 32),
             ("Ед.", "unit", 9), ("Кол-во", "qty", 11)]
# графы спецификации сверх обязательных: выводятся, только если в документе они заполнены
EXTRA = [("Код", "code", 16), ("Завод-изготовитель", "supplier", 24), ("Масса ед.", "mass", 11),
         ("Примечание", "note", 28)]
WORKS = [("Лист", "page", 7), ("Наименование работы", "name", 72), ("Ед.", "unit", 11), ("Кол-во", "qty", 11)]
CHECKS = [("Итог", "status", 19), ("Что сверяли", "type", 26), ("Позиция", "title", 48),
          ("Подробности", "detail", 72), ("Листы", "pages", 10)]
REPORT = [("Лист", "page", 7), ("Что не прочитано", "problem", 48), ("Текст", "text", 60)]

THIN = Side(style="thin", color="FFDEDEDE")
HEAD_FILL = PatternFill("solid", fgColor="FFEBEBEB")


def _value(v):
    """Числа — числами, чтобы в Excel их можно было складывать; остальное — текстом."""
    if v is None or isinstance(v, (int, float)):
        return v
    text = ILLEGAL_CHARACTERS_RE.sub("", str(v)).strip()
    return text or None


def _number(v):
    """Графа «Масса ед.» хранится текстом: «0,15» → 0.15, а «—» или «1,2/3» остаются как есть."""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*", str(v or ""))
    return float(m.group(1).replace(",", ".")) if m else v


def _sheet(book: Workbook, title: str, columns: list[tuple], rows: list[dict]) -> None:
    ws = book.create_sheet(title)
    for c, (head, _, width) in enumerate(columns, 1):
        cell = ws.cell(1, c, head)
        cell.font, cell.fill = Font(bold=True), HEAD_FILL
        cell.alignment = Alignment(vertical="center", horizontal="right" if head in ("Кол-во", "Масса ед.") else "left")
        cell.border = Border(bottom=Side(style="thin", color="FF111111"))
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[1].height = 24
    for r, row in enumerate(rows, 2):
        for c, (_, field, _) in enumerate(columns, 1):
            value = _value(row.get(field))
            cell = ws.cell(r, c, value)
            if isinstance(value, str):
                cell.data_type = "s"  # распознанный текст с «=» в начале — не формула
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str),
                                       horizontal="left" if field == "page" else None)
            cell.border = Border(bottom=THIN)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"
    # печать: по ширине листа, шапка на каждой странице
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"


def to_xlsx(result: dict) -> bytes:
    """Книга из результата интерфейса: materials, works, checks, report."""
    book = Workbook()
    book.remove(book.active)
    materials = [{**m, "mass": _number(m.get("mass"))} for m in result["materials"]]
    _sheet(book, "Материалы", MATERIALS + [c for c in EXTRA if any(m.get(c[1]) for m in materials)], materials)
    _sheet(book, "Работы", WORKS, result["works"])
    if result.get("checks"):
        order = list(STATUS)
        _sheet(book, "Сверка", CHECKS, [
            {"status": STATUS[c["status"]], "type": CHECK_KIND.get(c["type"], c["type"]), "title": c["title"],
             "detail": c["detail"], "pages": ", ".join(str(n) for n in sorted({x["page"] for x in c["drawing"] + c["table"]}))}
            for c in sorted(result["checks"], key=lambda c: order.index(c["status"]))])
    if result.get("report"):
        _sheet(book, "Не прочитано", REPORT, result["report"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
