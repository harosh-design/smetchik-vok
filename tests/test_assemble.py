"""Сборка строк ответа на синтетических таблицах (правила задания)."""
from smetchik.assemble import Report, assemble_materials, assemble_works, clean_mark, fix_twins
from tests.helpers import c, table


def works(rows, page=5):
    # служебные поля («_rows» — откуда взята строка) в ответ не входят
    return [{k: v for k, v in w.items() if not k.startswith("_")}
            for w in assemble_works([table("vor", rows, page)], Report())]


def test_subitem_joins_parent_name():
    w = works([
        ["1", "Прокладка кабеля", "", ""],
        ["", c("– в лотке", 0.5), "км", "0,02"],
    ])
    assert w == [{"page": 5, "name": "Прокладка кабеля в лотке", "unit": "км", "qty": 0.02}]


def test_needed_quantity_block_is_not_works():
    w = works([
        ["1", "Сварка волокон", "шт", "6"],
        ["2", "Потребное кол-во", "", ""],
        ["", c("- муфта", 0.5), "шт", "1"],
        ["", c("- кабель", 0.5), "км", "0,1"],
        ["3", "Разработка грунта вручную", "м3", "1,5"],
    ])
    assert [x["name"] for x in w] == ["Сварка волокон", "Разработка грунта вручную"]


def test_double_values_split_and_dash_dropped():
    w = works([
        ["1", "Установка плит", c("шт./м²", sup="2"), "4/1"],
        ["2", "Котлованы:", "", ""],
        ["", c("- рытье мех./руч.", 0.5), c("м3"), "-/1,5"],
    ])
    assert [(x["name"], x["unit"], x["qty"]) for x in w] == [
        ("Установка плит", "шт", 4), ("Установка плит", "м2", 1),
        ("Котлованы рытье мех./руч", "м3", 1.5),
    ]


def test_section_title_and_continuation():
    w = works([
        [c(""), c("Грунт", 0.4), "", ""],
        ["4", "Устройство колодца полимерно-", "шт", "2"],
        ["", c("песчаного в составе:", 0.0), "", ""],
        ["", c("Канализация", 0.4), "", ""],
        ["", c("- рытье", 0.5), "м3", "3"],
    ])
    assert w[0]["name"] == "Устройство колодца полимерно- песчаного в составе"
    assert w[1]["name"] == "рытье"  # после заголовка раздела родителя нет


def test_empty_row_breaks_continuation():
    w = works([
        ["1", "Уплотнение грунта", "м3", "0,24"],
        ["", "", "", ""],
        ["", c("Объем работ", 0.05), "", ""],
    ])
    assert w[0]["name"] == "Уплотнение грунта"


def test_subitem_without_quantity_is_skipped():
    w = works([["1", "Монтаж", "", ""], ["", c("- деталь", 0.5), "", ""]])
    assert w == []


def test_unreadable_quantity_reported_not_guessed():
    rep = Report()
    w = assemble_works([table("vor", [["1", "Монтаж", "шт", "?x"]])], rep)
    assert w == [] and rep.items and rep.items[0]["problem"] == "количество не прочитано"


def test_materials():
    m = assemble_materials([table("spec", [
        ["1", "2", "3", "4", "5"],                              # номера граф
        ["", "1. КАБЕЛЬНЫЕ ИЗДЕЛИЯ", "", "", ""],               # раздел
        ["", "1.1 Кабель волоконно-оптический", "ОКЛ-0,22-4", "км", "0,15"],
        ["", "1.2 Провод медный, с изоляцией", "ПуГВ-6", "", ""],
        ["", "сечением 6мм2", "ТУ BY 1", "м", "2"],             # продолжение с количеством
        ["4.2", "Муфта оптическая", "", "шт", "1"],             # позиция в своей графе
        ["", "2. ТРУБЫ", "", "м2", "2"],                        # раздел с числом — не позиция
        ["", "2.1 Без количества", "", "", ""],
    ], page=8)], Report())
    assert [(x["pos"], x["name"], x["mark"], x["unit"], x["qty"]) for x in m] == [
        ("1.1", "Кабель волоконно-оптический", "ОКЛ-0,22-4", "км", 0.15),
        ("1.2", "Провод медный, с изоляцией сечением 6мм2", "ПуГВ-6 ТУ BY 1", "м", 2),
        ("4.2", "Муфта оптическая", "", "шт", 1),
    ]
    assert all(x["page"] == 8 for x in m)


def test_struck_value_without_replacement_is_reported():
    from smetchik.tables import Cell
    q = Cell(text="", struck=["29"])
    rep = Report()
    w = assemble_works([table("vor", [["1", "Прокладка трубы", "м", q]])], rep)
    assert w == [] and "зачёркнуто" in rep.items[0]["text"]


def test_struck_value_with_replacement_uses_replacement():
    from smetchik.tables import Cell
    q = Cell(text="31", lines=[("31", 0.9)], struck=["29"])
    w = assemble_works([table("vor", [["1", "Прокладка трубы", "м", q]])], Report())
    assert w[0]["qty"] == 31


def test_two_competing_values_are_not_guessed():
    from smetchik.tables import Cell
    q = Cell(text="29\n31", lines=[("29", 0.9), ("31", 0.8)])
    rep = Report()
    w = assemble_works([table("vor", [["1", "Прокладка трубы", "м", q]])], rep)
    assert w == [] and "несколько значений" in rep.items[0]["text"]


def test_needed_qty_without_number_and_page_start_title():
    rows5 = [["1", "Сварка", "шт", "4"],
             ["", "Потребное кол-во", "", ""],          # номер не прочитан
             ["", c("- муфта", 0.5), "шт", "1"]]
    rows6 = [["", "Котлованы:", "", ""],                 # номер не прочитан, первая строка листа
             ["", c("- рытье", 0.5), "м3", "2,4"]]
    w = assemble_works([table("vor", rows5, 5), table("vor", rows6, 6)], Report())
    assert [x["name"] for x in w] == ["Сварка", "Котлованы рытье"]


def test_numbered_row_without_name_ends_previous_work():
    rows6 = [["5", "Планировка площадей", "м2", "28"]]
    rows7 = [["6", "", "", ""],                          # «Котлованы:» не прочитано
             ["", c("- рытье", 0.5), "м3", "2,4"]]
    rep = Report()
    w = assemble_works([table("vor", rows6, 6), table("vor", rows7, 7)], rep)
    assert w[1]["name"] == "рытье" and any("не прочитано" in i["problem"] for i in rep.items)


# ---------- служебное поле «_rows»: откуда взята строка (для подсветки в интерфейсе) ----------

def test_materials_report_the_rows_they_come_from():
    # позиция на двух строках таблицы: «_rows» — диапазон [начальная, конечная]
    m = assemble_materials([table("spec", [
        ["1", "2", "3", "4", "5"],                            # номера граф (строка 1, пропускается)
        ["", "1.1 Кабель волоконно-", "", "", ""],                # строка 2 — начало позиции
        ["", "-оптический", "ОКЛ-0,22-4", "км", "0,15"],          # строка 3 — конец позиции
    ], page=8)], Report())
    assert len(m) == 1
    assert m[0]["_rows"] == [2, 3]
    assert m[0]["name"] == "Кабель волоконно- -оптический"


def test_single_row_material_starts_and_ends_on_same_row():
    m = assemble_materials([table("spec", [
        ["1", "2", "3", "4", "5"],                     # номера граф (строка 1)
        ["", "1.1 Кабель", "ОКЛ", "км", "0,15"],       # строка 2 — вся позиция здесь
    ], page=8)], Report())
    assert m[0]["_rows"] == [2, 2]


def test_works_cite_the_row_their_quantity_sits_on():
    # у работ «_rows» — строка, где стоит количество; имя может тянуться с предыдущей,
    # но highlighting всё равно указывает на строку с числом
    w = assemble_works([table("vor", [
        ["1", "Прокладка кабеля", "", ""],                # строка 1 — имя без количества
        ["", c("– в лотке", 0.5), "км", "0,02"],          # строка 2 — продолжение и количество
    ], page=5)], Report())
    assert w[0]["_rows"] == [2, 2]


def test_materials_read_all_spec_columns():
    cols = ["pos", "name", "mark", "code", "supplier", "unit", "qty", "mass", "note"]
    m = assemble_materials([table("spec", [
        ["4", "Труба стальная электросварная", "ГОСТ 10704-91", "", "", "м", "11,5", "", "Футляр"],
        ["1", "Задвижка клиновая", "", "", "", "шт", "1", "416,0", ""],
        ["", "фланцевая DN 300", "30с41нж", "", "", "", "", "", ""],
    ], page=7, cols=cols)], Report())
    assert [(x["name"], x["mark"], x["mass"], x["note"]) for x in m] == [
        ("Труба стальная электросварная", "ГОСТ 10704-91", "", "Футляр"),
        ("Задвижка клиновая фланцевая DN 300", "30с41нж", "416,0", ""),
    ]
    from smetchik.pipeline import public
    assert set(public({"materials": m})["materials"][0]) == {"page", "pos", "name", "mark", "unit", "qty"}


def test_gost_and_letters_in_sizes():
    from smetchik.assemble import clean_name, fix_twins
    assert fix_twins("FОСТ 10704 - 91") == "ГОСТ 10704 - 91"
    assert fix_twins("FOCT 3634 - 99") == "ГОСТ 3634 - 99"
    assert clean_name("по ГОСт 12815 - 80") == "по ГОСТ 12815 - 80"
    assert clean_name("Колонка с приводом Дуз00 тип V") == "Колонка с приводом Ду300 тип V"
    assert clean_name("размер в плане 300Ох200омм") == "размер в плане 3000х2000мм"
    assert clean_name("в 2о ряда, 10 оси") == "в 2о ряда, 10 оси"  # неоднозначное не трогаем
    assert clean_name("Тостер") == "Тостер"


def test_mark_words_and_latin_codes():
    from smetchik.assemble import clean_mark, clean_name
    assert clean_mark("ПуГВ-6") == "ПуГВ-6"
    assert clean_name("ПЭ100 315 SОR17 питьевая") == "ПЭ100 315 SOR17 питьевая"  # «О» кириллицей → латиница
    assert clean_name("SDR-ПЭ") == "SDR-ПЭ"


def test_split_rows_remember_source_value():
    # «шт./м² 8/2» — две записи; интерфейсу нужно знать, что они из одной строки документа
    from smetchik.pipeline import public

    w = assemble_works([table("vor", [
        ["6", "Установка плит 50x50", c("шт./м", sup="2"), "8/2"],
        ["7", "Устройство основания", "шт./м3", "–/1,5"],
    ])], Report())
    assert [(r["unit"], r["qty"], r.get("_split")) for r in w] == [
        ("шт", 8, "шт/м2 8/2"), ("м2", 2, "шт/м2 8/2"), ("м3", 1.5, None)]
    assert "_split" not in public({"works": w, "materials": []})["works"][0]


# ---------- спецификация и ведомость без номеров ----------

def materials(*tables, report=None):
    return assemble_materials(list(tables), report or Report())


def names(items):
    return [(x["name"], x["qty"]) for x in items]


def test_unnumbered_spec_is_split_by_blank_rows_and_sections():
    m = materials(table("spec", [
        ["", c("Оборудование", 0.4), "", "", ""],
        ["", "Светильник потолочный,", "СП-1", "шт", "4"],
        ["", "белый, 36Вт", "", "", ""],
        ["", "", "", "", ""],
        ["", "Щит навесной", "ЩН-12", "шт", "1"],
        ["", c("Материал", 0.4), "", "", ""],
        ["", "Лоток перфорированный", "ЛП-100", "м", "25"],
    ]))
    assert names(m) == [("Светильник потолочный, белый, 36Вт", 4), ("Щит навесной", 1), ("Лоток перфорированный", 25)]
    assert [x["mark"] for x in m] == ["СП-1", "ЩН-12", "ЛП-100"]


def test_unnumbered_spec_without_gaps_follows_quantity_row():
    first = materials(table("spec", [
        ["", "Светильник потолочный,", "", "шт", "4"],
        ["", "белый", "", "", ""],
        ["", "Щит навесной,", "", "шт", "1"],
        ["", "серый", "", "", ""],
    ]))
    last = materials(table("spec", [
        ["", "Светильник потолочный,", "", "", ""],
        ["", "белый", "", "шт", "4"],
        ["", "Щит навесной,", "", "", ""],
        ["", "серый", "", "шт", "1"],
    ]))
    assert names(first) == names(last) == [("Светильник потолочный, белый", 4), ("Щит навесной, серый", 1)]


def test_quantity_above_the_name_belongs_to_the_block():
    m = materials(table("spec", [
        ["", "", "", "шт", "3"],
        ["", "Муфта соединительная", "МС-4", "", ""],
        ["", "", "", "", ""],
        ["", "Зажим", "", "шт", "8"],
    ]))
    assert names(m) == [("Муфта соединительная", 3), ("Зажим", 8)]


def test_capitals_code_with_digits_is_not_a_section():
    m = materials(table("spec", [
        ["", "Сервер стоечный 2U", "", "шт", "1"],
        ["", "480L/32D/2GLAN/IPMI", "", "", ""],
        ["", "", "", "", ""],
        ["", "Монитор", "", "шт", "2"],
    ]))
    assert names(m) == [("Сервер стоечный 2U 480L/32D/2GLAN/IPMI", 1), ("Монитор", 2)]


def test_unnumbered_name_continues_on_next_page():
    m = materials(
        table("spec", [["", "Монитор", "", "шт", "2"], ["", "", "", "", ""], ["", "Шкаф напольный,", "", "шт", "1"]], 1),
        table("spec", [["", "дверь стеклянная", "", "", ""], ["", "", "", "", ""], ["", "Полка", "", "шт", "3"],
                       ["", "", "", "", ""], ["", "Замок", "", "шт", "1"]], 2))
    assert names(m) == [("Монитор", 2), ("Шкаф напольный, дверь стеклянная", 1), ("Полка", 3), ("Замок", 1)]
    assert [x["page"] for x in m] == [1, 1, 2, 2]


def test_quantity_without_a_name_is_reported():
    rep = Report()
    m = materials(table("spec", [
        ["", "Монитор", "", "шт", "2"], ["", "", "", "", ""], ["", "", "", "шт", "5"],
        ["", "", "", "", ""], ["", "Полка", "", "шт", "3"],
    ]), report=rep)
    assert names(m) == [("Монитор", 2), ("Полка", 3)]
    assert [x["problem"] for x in rep.items] == ["количество без наименования"]


def test_unnumbered_works():
    w = works([
        [c(""), c("Склад", 0.4), "", ""],
        ["", "Установка светильников", "шт", "4"],
        ["", "Прокладка лотка – 160м\nИз них по стене – 140м", "", ""],
        ["", "Подключение щита и", "", ""],
        ["", "светильников", "шт", "1"],
        ["", "", "", ""],
        ["", "Проверка освещения", "", ""],
    ])
    assert [(x["name"], x["unit"], x["qty"]) for x in w] == [
        ("Установка светильников", "шт", 4), ("Прокладка лотка", "м", 160),
        ("Прокладка лотка, из них по стене", "м", 140), ("Подключение щита и светильников", "шт", 1),
    ]


def test_inline_quantity_is_left_in_numbered_works():
    w = works([["1", "Прокладка лотка", "м", "20"], ["", "в том числе по стене – 15м", "", ""]])
    assert [x["qty"] for x in w] == [20]


def test_latin_part_of_a_hyphenated_word():
    assert fix_twins("IP-камера") == "IP-камера"
    assert fix_twins("IP-АТС") == fix_twins("IP-AТС") == "IP-АТС"  # во втором «А» — латинская
    assert fix_twins("нг(A)-HFLTx") == "нг(A)-HFLTx"
    assert fix_twins("OKT-0,22") == "ОКТ-0,22"


def test_stray_space_inside_a_mark():
    assert clean_mark("TLK-FAN4- TERM-BK") == "TLK-FAN4-TERM-BK"
    assert clean_mark("ВВГнг - 3х1,5") == "ВВГнг - 3х1,5"
