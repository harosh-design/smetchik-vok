"""Конвейер разбора: PDF → листы → тип листа → таблицы → строки ответа; надписи чертежей → сверка."""
from __future__ import annotations

from dataclasses import asdict

from .assemble import EXTRA_FIELDS, Report, assemble_materials, assemble_works, split_units
from .classify import MIN_COLUMNS, classify, near_kind
from .context import settle_ties
from .crosscheck import crosscheck
from .drawings import read_drawing
from .pages import prepare, render
from .tables import Table, find_table


def public(answer: dict) -> dict:
    """Ответ в формате answer.json: без служебных ключей (начинаются с «_») и без граф,
    которых нет в формате ответа (код, завод, масса, примечание — только для интерфейса)."""
    return {k: [{f: v for f, v in row.items() if not f.startswith("_") and f not in EXTRA_FIELDS}
                for row in rows]
            for k, rows in answer.items() if not k.startswith("_")}


def settle_document(tables: list[Table]) -> None:
    """Сравниваем только наименования. Шапки, марки и примечания не голосуют."""
    cells = [row[t.roles["name"]] for t in tables if t.cells and "name" in t.roles
             for row in t.cells[t.header_rows:]]
    lines = [(i, reading) for i, cell in enumerate(cells) for reading in cell.readings]
    texts = settle_ties([r.text for _, r in lines], [r.ties for _, r in lines],
                        groups=[i for i, _ in lines], corrections=[r.corrections for _, r in lines])
    for (_, reading), text in zip(lines, texts, strict=True):
        reading.text = text
        reading.ties.clear()
    for cell in cells:
        if cell.readings:
            cell.lines = [(r.text.strip(), score) for r, (_, score) in zip(cell.readings, cell.lines, strict=True)]
            cell.text = "\n".join(t for t, _ in cell.lines)


def _trace(tables: list[Table]):
    for table in tables:
        for row_no, row in enumerate(table.cells, 1):
            for col, cell in enumerate(row):
                for line_no, reading in enumerate(cell.readings, 1):
                    yield {"page": table.page, "row": row_no, "role": table.role_of(col), "line": line_no,
                           "raw": reading.raw, "text": reading.text,
                           "corrections": [asdict(c) for c in sorted(reading.corrections, key=lambda c: c.start)]}


def _box(ln) -> list[int]:
    return [round(v) for v in (ln.x0, ln.y0, ln.x1, ln.y1)]


def _row(event: dict) -> dict:
    """Прочитанная строка таблицы для показа: черновой текст ячеек, единицы — как в ответе."""
    cells = event.pop("cells")
    for f in ("name", "mark", "qty"):
        event[f] = " ".join(cells[f].text.split()) if f in cells else ""
    event["unit"] = "/".join(split_units(cells["unit"])) if "unit" in cells else ""
    return event


def _labels(page: int, blocks) -> dict:
    """Надписи чертежа для показа: все рамки и тексты выносок с длинами."""
    return {"t": "labels", "page": page, "boxes": [[round(v) for v in t.box] for b in blocks for t in b.lines],
            "lengths": [" ".join(t.text for t in b.lines) for b in blocks
                        if b.lengths and not (b.legend or b.notes)]}


def run(pdf_path: str, progress=None, keep: dict | None = None, trace: list[dict] | None = None,
        watch=None) -> dict:
    """Разбор PDF. progress(этап, сделано, всего) — для интерфейса. В keep записываем
    листы и сетки таблиц, в trace — принятые текстовые строки и исправления до сборки.
    watch(событие) — подробный ход разбора: словари с ключом «t» (step — начало этапа, page — взялись
    за лист, raw/upright — изображение листа до и после выпрямления, lines, table, row, labels — что
    на нём найдено). На ответ не влияет.
    «_crosscheck» — сверка спецификации, ВОР и чертежей (только отчёт, ответ не меняет)."""
    say = progress or (lambda *a: None)
    tell = watch or (lambda event: None)
    table_watch = watch and (lambda event: watch(_row(event) if event["t"] == "row" else event))
    say("Рендер листов", 0, 1)
    tell({"t": "step", "step": "open", "of": 1})
    raws = render(pdf_path)
    n = len(raws)
    if watch:
        for i, raw in enumerate(raws, 1):
            tell({"t": "raw", "page": i, "image": raw})
    tell({"t": "step", "step": "read", "of": n})
    pages = []
    for i, raw in enumerate(raws, 1):
        say(f"Лист {i} из {n}: поворот, наклон, распознавание", i - 1, n)
        tell({"t": "page", "step": "read", "page": i, "i": i})
        page = prepare(i, raw, watch=watch)
        classify(page)
        pages.append(page)
        if watch:
            tell({"t": "lines", "page": i, "kind": page.kind, "boxes": [_box(ln) for ln in page.lines]})
    tables = []
    todo = [p for p in pages if p.kind != "other" or near_kind(p)]
    tell({"t": "step", "step": "tables", "of": len(todo)})
    for j, page in enumerate(todo):
        say(f"Таблица на листе {page.number}: ячейки", j, len(todo))
        tell({"t": "page", "step": "tables", "page": page.number, "i": j + 1})
        if page.kind == "other":
            # шапка опознана не целиком: решают ячейки шапки, прочитанные по сетке
            page.kind = near_kind(page)
            table = find_table(page, min_roles=MIN_COLUMNS, watch=table_watch)
            if table is None:
                page.kind = "other"
        else:
            table = find_table(page, watch=table_watch)
        if table is not None:
            tables.append(table)
    settle_document(tables)
    drawings = [p for p in pages if p.kind == "other"]
    blocks = []
    tell({"t": "step", "step": "drawings", "of": len(drawings)})
    for j, page in enumerate(drawings):
        say(f"Чертёж на листе {page.number}: надписи", j, len(drawings))
        tell({"t": "page", "step": "drawings", "page": page.number, "i": j + 1})
        found = read_drawing(page)
        blocks += found
        if watch:
            tell(_labels(page.number, found))
    if trace is not None:
        trace.extend(_trace(tables))
    if keep is not None:
        keep["pages"] = {p.number: (p.image, p.kind) for p in pages}
        keep["tables"] = {t.page: (t.xs, t.ys) for t in tables}
    say("Сборка ответа", 0, 1)
    tell({"t": "step", "step": "assemble", "of": 1})
    report = Report()
    materials = assemble_materials(tables, report)
    works = assemble_works(tables, report)
    check = crosscheck(materials, works, blocks)
    return {"materials": materials, "works": works, "_report": report.items, "_crosscheck": check}
