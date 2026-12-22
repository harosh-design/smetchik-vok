"""Шаг 4: строки таблиц → работы (ведомость объёмов работ) и материалы (спецификация).

Правила общие для форм ВОР и спецификации по ГОСТ 21.110; ничего не завязано на конкретный документ.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .lexicon import fix_six
from .tables import Cell, Table, clean_numeric, looks_numeric
from .units import norm_unit_token

# ---------- единицы ----------


def split_units(cell: Cell) -> list[str]:
    """Единицы из ячейки; двойная единица «шт./м²» даёт две."""
    text = " ".join(cell.text.split())
    if not text:
        return []
    parts = [p for p in re.split(r"\s*/\s*", text) if p.strip(" .")]
    # индекс относится к последней части (к «м»)
    return [norm_unit_token(p, cell.sup if i == len(parts) - 1 else "") for i, p in enumerate(parts)]


# ---------- количества ----------

NUMBER = re.compile(r"^\d+(?:[.,]\d+)?$")
DASHES = "-–—−"


def parse_qty(cell: Cell) -> list[float | None]:
    """Значения из ячейки количества; двойное «4/1» даёт два. Прочерк и ноль → None (не пишется).

    Несколько отдельных чисел в одной ячейке (напечатанное и вписанное рядом без зачёркивания)
    и зачёркнутое значение без читаемой замены — ошибка: какое верное, не угадываем.
    """
    lines = [clean_numeric(t) for t, _ in cell.lines] if cell.lines else [clean_numeric(cell.text)]
    numbers = [t for t in lines if NUMBER.match(t)]
    if len(numbers) >= 2 and len(set(numbers)) == 1:
        lines = numbers[:1]  # одно и то же значение, прочитанное дважды, — не спор
        cell = Cell(text=lines[0], lines=[(lines[0], 1.0)])
    elif len(numbers) >= 2:
        raise ValueError("несколько значений: " + " | ".join(lines))
    if cell.struck and not cell.text.strip():
        raise ValueError("зачёркнуто без замены: " + " | ".join(cell.struck))
    text = clean_numeric(cell.text.replace("\n", ""))
    if not text:
        return []
    out: list[float | None] = []
    for part in text.split("/"):
        part = part.strip()
        if not part or all(ch in DASHES for ch in part):
            out.append(None)
            continue
        if not NUMBER.match(part):
            raise ValueError(part)
        v = float(part.replace(",", "."))
        out.append(v if v != 0 else None)
    return out


def as_number(v: float) -> float | int:
    return int(v) if v.is_integer() else v


# ---------- наименования ----------

LEAD_JUNK = re.compile(rf"^[\s.,·_•*{re.escape(DASHES)}]+")
TRAIL_JUNK = re.compile(r"[\s.,·_…:;]+$")


def is_dash_line(text: str) -> bool:
    t = text.lstrip(" .,·_•*")
    return bool(t) and t[0] in DASHES


# латинские буквы, неотличимые от кириллических по начертанию
LATIN_TWINS = str.maketrans("ABCEHKMOPTXYaceopxy", "АВСЕНКМОРТХУасеорху")
CYR_TWINS = str.maketrans("АВСЕНКМОРТХУасеорху", "ABCEHKMOPTXYaceopxy")
CYR_TWINS_SET = set("АВСЕНКМОРТХУасеорху")
LATIN_TWIN_SET = set("ABCEHKMOPTXYaceopxy")
CYR = re.compile(r"[а-яёА-ЯЁ]")
LAT = re.compile(r"[a-zA-Z]")


LETTER_RUN = re.compile(r"([A-Za-zА-Яа-яЁё]+)")


def _latin_run(part: str) -> bool:
    """Часть слова целиком латиницей, и не только из двойников: «IP», «HFLTx»."""
    return len(part) >= 2 and all(LAT.match(ch) for ch in part) and any(ch not in LATIN_TWIN_SET for ch in part)


def _cyrillic_run(part: str, solid: int) -> bool:
    """Часть слова, где кириллица настоящая: есть буква без двойника, либо вся часть из двойников («АТС»),
    а в слове меньше двух латинских букв без двойников (solid) — иначе и она латинская («SОR», «LС/UРС»)."""
    found = set(CYR.findall(part))
    twins = found <= CYR_TWINS_SET and set(LAT.findall(part)) <= LATIN_TWIN_SET
    return bool(found) and (not found <= CYR_TWINS_SET or solid < 2 and twins and len(part) >= 3)


def fix_twins(text: str) -> str:
    """Слово, где латиница — только двойники кириллицы, а рядом есть кириллица или само оно
    из двойников целиком (ОКТ, ТУ, КРС), переводим в кириллицу. Настоящая латиница
    (SDR, LC/UPC, EMS) содержит буквы без двойников и остаётся."""
    out = []
    for tok in re.split(r"(\s+)", text):
        parts = LETTER_RUN.split(tok)
        solid = sum(ch not in LATIN_TWIN_SET for ch in LAT.findall(tok))
        if any(map(_latin_run, parts)) and any(_cyrillic_run(p, solid) for p in parts):
            # «IP-камера», «IP-АТС», «нг(А)-HFLTx»: латинская часть — сама по себе, остальное — как обычно
            out.append("".join(p if _latin_run(p) else _fix_word(p) for p in parts))
        else:
            out.append(_fix_word(tok))
    # код страны в обозначении «ТУ BY …» остаётся латиницей
    text = re.sub(r"\b(ТУ)\s+ВУ\b", r"\1 BY", "".join(out))
    return fix_digits(fix_standards(text))


def _fix_word(tok: str) -> str:
    letters = LAT.findall(tok)
    if letters and all(ch in "ABCEHKMOPTXYaceopxy" for ch in letters):
        if CYR.search(tok) or len(letters) >= 2:
            tok = tok.translate(LATIN_TWINS)
    elif (sum(ch not in "ABCEHKMOPTXYaceopxy" for ch in letters) >= 2 and CYR.search(tok)
          and all(ch in CYR_TWINS_SET for ch in CYR.findall(tok))):
        # латинское слово (не меньше двух букв без двойников), где кириллица — только двойники
        # («SОR», «LС/UРС»): в латиницу
        tok = tok.translate(CYR_TWINS)
    elif letters and CYR.search(tok):
        # смешанное слово с «настоящей» латиницей и кириллицей без двойников: двойники в кириллицу
        tok = "".join(ch.translate(LATIN_TWINS) if ch in "ABCEHKMOPTXYaceopxy" else ch for ch in tok)
    # «3апас»: цифра 3 в начале кириллического слова — это «З»
    return re.sub(r"^3(?=[а-яё]{3,})", "З", tok)


# «ГОСТ», прочитанный как «FОСТ», «ГОСт», «TOCT», «гост»: первая буква Г/F/T/Γ, дальше О, С, Т
# в любом регистре и алфавите; за ним — пробел, номер или конец строки
GOST = re.compile(r"(?<![A-Za-zА-Яа-яЁё])[ГгFfTtТΓ][ОоOo0][СсCc][ТтTt](?=[\s\d.\-–Р]|$)")


def fix_standards(text: str) -> str:
    return GOST.sub("ГОСТ", text)


# буквы на месте цифр внутри размеров: «Дуз00» → «Ду300», «300Ох200омм» → «3000х2000мм».
# «з» — перед цифрой после цифры, начала слова или условного прохода (Ду, DN, Dy);
# «о» — после цифры, перед цифрой, «х» размера или единицей длины
Z_DIGIT = re.compile(r"(?:(?<=\d)|(?<![А-Яа-яЁёA-Za-z])|(?<=Ду)|(?<=ДУ)|(?<=ду)|(?<=DN)|(?<=Dy))[зЗ](?=\d)")
O_DIGIT = re.compile(r"(?<=\d)[оОoO]+(?=\d|[хx×]\d|(?:мм|см|м)(?![А-Яа-яЁё]))")


def fix_digits(text: str) -> str:
    text = Z_DIGIT.sub("3", text)
    return O_DIGIT.sub(lambda m: "0" * len(m.group()), text)


def clean_name(text: str) -> str:
    t = fix_six(fix_twins(" ".join(text.split())))
    t = LEAD_JUNK.sub("", t)
    t = TRAIL_JUNK.sub("", t)
    return re.sub(r"(\s*\.\s*){2,}$", "", t).strip()



def clean_mark(text: str) -> str:
    """Марка — в основном коды и обозначения. Слова строчными уже прочитаны по словарю при
    распознавании (decode.py), здесь — только латинские двойники и цифры."""
    text = fix_twins(" ".join(text.split()))
    return re.sub(r"(?<=[A-Z0-9])- (?=[A-Z])", "-", text)  # «TLK-FAN4- TERM-BK»: пробел от разрядки букв


def has_value(c: Cell) -> bool:
    """В ячейке есть значение — пусть и зачёркнутое (тогда о нём нужно сообщить, а не молчать)."""
    return bool(c.text.strip() or c.struck)


def cell_text(cell: Cell) -> str:
    return " ".join(cell.text.split())


NEEDED_QTY = ["потребное кол во", "потребное количество"]
CENTER_INDENT = 0.15  # текст без номера с таким отступом — заголовок раздела (по центру)


def is_needed_qty(text: str) -> bool:
    t = re.sub(r"[^а-яё ]+", " ", text.lower()).strip()
    t = " ".join(t.split())
    return any(fuzz.ratio(v, t) >= 80 or fuzz.partial_ratio(v, t) >= 90 for v in NEEDED_QTY) and len(t) < 40


# ---------- результат ----------

@dataclass
class Report:
    """Что не удалось прочитать: в ответ не пишется, значения не подставляются."""
    items: list[dict] = field(default_factory=list)

    def add(self, page: int, row: int, what: str, text: str) -> None:
        self.items.append({"page": page, "row": row, "problem": what, "text": text})


def cell(table: Table, row: list[Cell], role: str) -> Cell:
    i = table.roles.get(role)
    return row[i] if i is not None else Cell()


def emit(out: list[dict], report: Report, page: int, r: int, base: dict, units: list[str],
         qtys: list[float | None], last_row: int | None = None) -> None:
    """Строка(и) ответа; двойные значения раскладываются по парам «единица — количество».
    Служебные поля (для показа в интерфейсе, в answer.json не попадают): «_rows» — строки
    таблицы, откуда взята запись; «_split» — у записей, разложенных из одного двойного значения,
    само это значение («шт/м2 8/2»)."""
    if not qtys:
        return
    if len(units) == len(qtys):
        pairs = list(zip(units, qtys))
    elif len(units) == 1:
        pairs = [(units[0], q) for q in qtys]
    else:
        report.add(page, r, "единицы и количества не сходятся", f"{units} / {qtys}")
        return
    rows = []
    for u, q in pairs:
        if q is None:
            continue
        if u.endswith("?"):
            report.add(page, r, "индекс единицы (² или ³) не прочитан", f"{base.get('name', '')} [{u}]")
            continue
        if not u or not re.search(r"[а-яёa-z]", u):
            report.add(page, r, "нет единицы", f"{base.get('name', '')} [{u}]")
            continue
        rows.append({"page": page, **base, "unit": u, "qty": as_number(q),
                     "_rows": [r, r if last_row is None else last_row]})
    if len(rows) > 1:
        split = "/".join(units) + " " + "/".join("–" if q is None else f"{q:g}".replace(".", ",") for q in qtys)
        for row in rows:
            row["_split"] = split
    out.extend(rows)


# ---------- работы ----------

# количество прямо в наименовании: «Прокладка кабеля – 160м»
INLINE_QTY = re.compile(rf"^(.*\S)\s*[{re.escape(DASHES)}]\s*(\d+(?:[.,]\d+)?)\s*([а-яёa-z]+[23²³]?)\.?$", re.I)
INLINE_UNITS = {"м", "м2", "м3", "км", "шт", "кг", "т", "компл"}
PART_OF = re.compile(r"^(?:из них|из него|в том числе|в т\.\s?ч)", re.I)


def inline_quantities(c: Cell) -> list[tuple[str, str, float]] | None:
    """Работы с количеством в самом наименовании, по строкам ячейки: [(наименование, единица, количество)].
    Только если так записана каждая строка; «из них …» и строка со строчной — часть первой."""
    out: list[tuple[str, str, float]] = []
    for line in c.text.split("\n"):
        m = INLINE_QTY.match(" ".join(line.split()))
        unit = norm_unit_token(m[3]) if m else ""
        if unit not in INLINE_UNITS:
            return None
        name = clean_name(m[1])
        if out and (name[:1].islower() or PART_OF.match(name)):
            name = f"{out[0][0]}, {name[:1].lower()}{name[1:]}"
        out.append((name, unit, float(m[2].replace(",", "."))))
    return out


def assemble_works(tables: list[Table], report: Report) -> list[dict]:
    works: list[dict] = []
    parent = ""  # наименование текущей работы (для подпунктов с тире)
    needed = False  # внутри блока «Потребное кол-во» — это материалы, не работы
    last_rows: list[dict] = []  # строки ответа последней работы (для продолжения наименования)
    pending = False  # в ведомости без номеров: наименование начато, количество ещё не встретилось

    for t in tables:
        if t.kind != "vor":
            continue
        last_rows = []  # продолжение наименования не переходит на другой лист
        fresh = True  # ещё не было ни одной строки на этом листе
        rows = body_rows(t)
        # без номеров работ новую работу от продолжения прежней отличает только прописная буква
        numbered = any(re.search(r"\d", cell_text(cell(t, t.cells[r], "num"))) for r in rows)
        for r in rows:
            row = t.cells[r]
            page_start, fresh = fresh, False
            begun, pending = pending, False
            name_cell = cell(t, row, "name")
            name = cell_text(name_cell)
            num = cell_text(cell(t, row, "num"))
            unit_cell, qty_cell = cell(t, row, "unit"), cell(t, row, "qty")
            has_qty = has_value(qty_cell)
            has_num = bool(re.search(r"\d", num))
            if not name and not has_qty:
                if has_num:
                    # номер новой работы есть, а наименование не прочитано: прежняя работа закончилась
                    report.add(t.page, r, "наименование работы не прочитано", f"№ {num}")
                    parent, needed = "", False
                else:
                    fresh = page_start
                last_rows = []  # пустая строка: дальше уже не продолжение
                continue
            if name and not is_dash_line(name) and is_needed_qty(name):
                # «Потребное кол-во» (с номером или без): дальше материалы до следующей работы
                parent, needed, last_rows = "", True, []
                continue

            if not numbered and not has_qty and (inline := inline_quantities(name_cell)):
                for full, unit, q in inline:
                    works.append({"page": t.page, "name": full, "unit": unit, "qty": as_number(q), "_rows": [r, r]})
                parent, needed, last_rows = "", False, []
                continue
            if begun and has_qty and not name[:1].isupper() and not is_dash_line(name):
                # начало наименования — строкой выше, количество — на последней
                parent = f"{parent} {clean_name(name)}".strip()
                name = parent

            dash = is_dash_line(name) or (not has_num and has_qty and name_cell.indent > CENTER_INDENT)
            if has_num or (not dash and has_qty):
                # новая работа
                needed = False
                parent = clean_name(name)
                last_rows = []
                if not has_qty:
                    continue
                full = parent
            elif dash:
                if needed:
                    continue
                sub = clean_name(name)
                full = f"{parent.rstrip(':')} {sub}".strip() if parent else sub
                last_rows = []
                if not has_qty:
                    continue
            else:
                # текст без номера и количества: заголовок раздела (по центру) или продолжение наименования
                if name_cell.indent > CENTER_INDENT and not name[:1].islower():
                    parent, needed, last_rows = "", False, []
                elif page_start and not name[:1].islower():
                    # первая строка листа без номера: новая работа (номер мог не прочитаться),
                    # а не продолжение наименования с прошлого листа
                    parent, needed, last_rows = clean_name(name), False, []
                    pending = not numbered
                elif not numbered and not begun and name[:1].isupper():
                    parent, needed, last_rows = clean_name(name), False, []
                    pending = True
                elif last_rows or parent:
                    pending = begun
                    tail = clean_name(name)
                    parent = f"{parent} {tail}".strip()
                    for w in last_rows:
                        w["name"] = f"{w['name']} {tail}".strip()
                continue

            try:
                qtys = parse_qty(qty_cell)
            except ValueError as e:
                report.add(t.page, r, "количество не прочитано", str(e))
                continue
            before = len(works)
            emit(works, report, t.page, r, {"name": full}, split_units(unit_cell), qtys)
            if has_num or not dash:
                last_rows = works[before:]
    return works


# ---------- материалы ----------

POSITION = re.compile(r"\d+(\.\d+)*\.?")
POS_PREFIX = re.compile(r"^\s*(\d+(?:\.\d+)+)\.?\s*")
SECTION_PREFIX = re.compile(r"^\s*\d+\.?\s*")
COLUMN_NUMBERS_MIN = 4  # строка с номерами граф «1 2 3 …» под шапкой


def is_column_numbers(row: list[Cell]) -> bool:
    """Строка с номерами граф под шапкой: почти все ячейки — малые целые, по возрастанию."""
    vals = [cell_text(c) for c in row if cell_text(c)]
    nums = [int(v.rstrip(".")) for v in vals if re.fullmatch(r"\d{1,2}\.?", v)]
    return (len(nums) >= COLUMN_NUMBERS_MIN and len(nums) >= 0.7 * len(vals)
            and all(a < b for a, b in zip(nums, nums[1:])))


def is_section_title(name: str) -> bool:
    letters = [ch for ch in SECTION_PREFIX.sub("", name) if ch.isalpha()]
    return len(letters) >= 3 and sum(ch.isupper() for ch in letters) / len(letters) >= 0.7


# графы спецификации сверх тех, что идут в оценку: код продукции, завод-изготовитель, масса единицы,
# примечание. В answer.json не попадают (формат ответа задан), в интерфейсе показываются.
EXTRA_FIELDS = ("code", "supplier", "mass", "note")


def extra_text(field: str, parts: list[str]) -> str:
    text = " ".join(" ".join(parts).split())
    if field == "mass":
        return clean_numeric(text) if looks_numeric(text) else text
    return fix_twins(text) if field == "code" else clean_name(text)


def body_rows(t: Table) -> list[int]:
    """Строки таблицы под шапкой, кроме строки с номерами граф."""
    return [r for r in range(t.header_rows, len(t.cells)) if not is_column_numbers(t.cells[r])]


def count_filled(t: Table) -> int:
    return sum(has_value(cell(t, t.cells[r], "qty")) for r in body_rows(t))


def has_positions(t: Table) -> bool:
    """Проставлены ли в спецификации номера позиций — в своей графе или перед наименованием."""
    return any(POSITION.fullmatch(cell_text(cell(t, t.cells[r], "pos")))
               or POS_PREFIX.match(cell_text(cell(t, t.cells[r], "name"))) for r in body_rows(t))


def new_item(page: int, row: int, pos: str = "") -> dict:
    return {"page": page, "row": row, "last_row": row, "pos": pos, "names": [], "marks": [], "unit": None, "qty": None,
            **{f: [] for f in EXTRA_FIELDS}}


def add_row(item: dict, t: Table, r: int) -> None:
    """Дописать к позиции тексты строки таблицы; количество — если оно есть."""
    row = t.cells[r]
    for key, role in (("names", "name"), ("marks", "mark"), *((f, f) for f in EXTRA_FIELDS)):
        if text := cell_text(cell(t, row, role)):
            item[key].append(text)
    if item["page"] == t.page:
        item["last_row"] = r
    if has_value(cell(t, row, "qty")):
        item["qty"], item["unit"] = cell(t, row, "qty"), cell(t, row, "unit")
    elif item["unit"] is None or not item["unit"].text.strip():
        item["unit"] = cell(t, row, "unit") if cell(t, row, "unit").text.strip() else item["unit"]


def group_by_blocks(t: Table, items: list[dict]) -> None:
    """Спецификация без номеров позиций: где кончается одна позиция и начинается другая, видно по
    пустым строкам, заголовкам разделов и количествам.

    Строки между пустыми — блок. Одно количество в блоке — одна позиция, на какой бы строке оно ни
    стояло. Несколько — позиции идут вплотную: по первой и последней строке блока видно, стоит
    количество в начале позиции или в конце.
    """
    rows = body_rows(t)
    qty = {r for r in rows if has_value(cell(t, t.cells[r], "qty"))}
    indents = sorted(cell(t, t.cells[r], "name").indent for r in qty)
    centred = bool(indents) and indents[len(indents) // 2] > CENTER_INDENT  # по центру набраны все наименования

    def is_title(r: int) -> bool:
        row, name = t.cells[r], cell(t, t.cells[r], "name")
        if r in qty or any(cell(t, row, f).text.strip() for f in ("mark", "unit", *EXTRA_FIELDS)):
            return False
        # прописными без отступа бывает и продолжение наименования — обозначение с цифрами
        capitals = is_section_title(cell_text(name)) and not re.search(r"\d", SECTION_PREFIX.sub("", cell_text(name)))
        return capitals or (name.indent > CENTER_INDENT and not centred)

    blocks: list[list[int]] = [[]]
    for r in rows:
        if r not in qty and not any(cell_text(cell(t, t.cells[r], f)) for f in ("name", "mark", *EXTRA_FIELDS)):
            blocks.append([])
        elif is_title(r):
            blocks += [None, []]  # раздел: через него наименование не продолжается
        else:
            blocks[-1].append(r)

    fresh = True  # на этом листе ещё не было позиций и разделов
    for block in blocks:
        if block is None:
            fresh = False
        if not block:
            continue
        named = [r for r in block if cell_text(cell(t, t.cells[r], "name"))]
        if fresh and items:
            # лист начинается с продолжения наименования: строки без количества и не с прописной буквы
            while block and block[0] not in qty and not cell_text(cell(t, t.cells[block[0]], "name"))[:1].isupper():
                add_row(items[-1], t, block.pop(0))
        fresh = False
        counted = [r for r in block if r in qty]
        if counted and not named and items and items[-1]["page"] == t.page and items[-1]["qty"] is None:
            add_row(items[-1], t, block.pop(0))  # количество отделено от наименования пустой строкой
            counted = counted[1:]
        if not block:
            continue
        if len(counted) < 2:
            starts = block[:1]
        elif block[0] not in qty and block[-1] in qty:  # количество — на последней строке позиции
            starts = [block[0]] + [block[block.index(r) + 1] for r in counted[:-1]]
        else:
            starts = [block[0]] + counted[1:]
        for r in block:
            if r in starts:
                items.append(new_item(t.page, r))
            add_row(items[-1], t, r)


def assemble_materials(tables: list[Table], report: Report) -> list[dict]:
    items: list[dict] = []  # позиции в работе: page, row, pos, name, mark, unit_cell, qty_cell
    current: dict | None = None
    numbered = True

    for t in tables:
        if t.kind != "spec":
            continue
        # на листе без номеров с одним количеством может быть и хвост позиции с прошлого листа
        numbered = has_positions(t) or (numbered and count_filled(t) < 2)
        if not numbered:
            group_by_blocks(t, items)
            current = None
            continue
        for r in range(t.header_rows, len(t.cells)):
            row = t.cells[r]
            if is_column_numbers(row):
                continue
            name = cell_text(cell(t, row, "name"))
            pos = cell_text(cell(t, row, "pos"))
            mark = cell_text(cell(t, row, "mark"))
            extra = {f: cell_text(cell(t, row, f)) for f in EXTRA_FIELDS}
            unit_cell, qty_cell = cell(t, row, "unit"), cell(t, row, "qty")
            if not (name or mark or has_value(qty_cell)):
                continue
            m = POS_PREFIX.match(name)
            if not POSITION.fullmatch(pos):
                pos = ""
            if m and not pos:
                pos, name = m.group(1), name[m.end():]
            if name and is_section_title(name) and not re.fullmatch(r"\d+\.\d+.*", pos):
                current = None
                continue
            if pos or current is None:
                current = new_item(t.page, r, pos.rstrip("."))
                items.append(current)
            if current["page"] == t.page:
                current["last_row"] = r  # последняя строка таблицы, относящаяся к позиции
            if name:
                current["names"].append(name)
            if mark:
                current["marks"].append(mark)
            for f, v in extra.items():
                if v:
                    current[f].append(v)
            if has_value(qty_cell) and current["qty"] is None:
                current["qty"], current["unit"] = qty_cell, unit_cell
                current["qty_page"], current["qty_row"] = t.page, r
            elif has_value(qty_cell):
                report.add(t.page, r, "второе количество у позиции, не использовано", cell_text(qty_cell))
            if unit_cell.text.strip() and current["unit"] is not None and not current["unit"].text.strip():
                current["unit"] = unit_cell

    materials: list[dict] = []
    for it in items:
        name = clean_name(" ".join(it["names"]))
        if it["qty"] is None:
            if name:
                report.add(it["page"], it["row"], "позиция без количества", name)
            continue
        if not name and not it["pos"]:
            report.add(it["page"], it["row"], "количество без наименования", cell_text(it["qty"]))
            continue
        try:
            qtys = parse_qty(it["qty"])
        except ValueError as e:
            report.add(it["page"], it["row"], "количество не прочитано", str(e))
            continue
        base = {"pos": it["pos"], "name": name, "mark": clean_mark(" ".join(it["marks"])),
                **{f: extra_text(f, it[f]) for f in EXTRA_FIELDS}}
        last = it.get("last_row")
        emit(materials, report, it["page"], it["row"], base, split_units(it["unit"]), qtys, last)
    return materials
