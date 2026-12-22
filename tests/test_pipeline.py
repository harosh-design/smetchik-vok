"""pipeline: public() убирает служебные ключи; run() отдаёт interface'у листы и сетки (keep)
и ход работы (progress). OCR здесь не needed — движок подменяется заглушками."""
import numpy as np
import pytest

import smetchik.pipeline as pipeline


# ---------- public(): формат answer.json ----------

def test_public_drops_service_keys_at_every_level():
    raw = {
        "materials": [{"page": 8, "name": "Кабель", "unit": "км", "qty": 0.15, "_rows": [2, 3]}],
        "works": [{"page": 5, "name": "Монтаж", "unit": "шт", "qty": 6, "_rows": [1, 1]}],
        "_report": [{"page": 8, "row": 2, "problem": "…", "text": "…"}],
    }
    assert pipeline.public(raw) == {
        "materials": [{"page": 8, "name": "Кабель", "unit": "км", "qty": 0.15}],
        "works": [{"page": 5, "name": "Монтаж", "unit": "шт", "qty": 6}],
    }


def test_public_keeps_empty_lists_and_does_not_mutate_input():
    raw = {"materials": [], "works": [], "_report": []}
    snapshot = {"materials": [], "works": [], "_report": []}
    out = pipeline.public(raw)
    assert out == {"materials": [], "works": []}
    assert raw == snapshot  # вход не испорчен


def test_public_drops_a_row_whose_only_extra_key_is_service():
    # строка из одних служебных полей остаётся пустым словарём, а не исчезает
    assert pipeline.public({"works": [{"_rows": [1, 2]}], "materials": []}) == {
        "works": [{}], "materials": []}


# ---------- run(): keep (листы и сетки) и progress (ход работы) ----------

EMPTY_CHECK = {"summary": {"differs": 0, "missing": 0, "close": 0, "ok": 0}, "checks": []}

class _FakePage:
    def __init__(self, number, kind, image):
        self.number = number
        self.kind = kind
        self.image = image


class _FakeTable:
    def __init__(self, page, xs, ys):
        self.page = page
        self.xs = xs
        self.ys = ys
        self.cells = []


def _stub(monkeypatch, pages, tables_by_page):
    """Подменяет тяжёлые зависимости run(): рендер, поворот/наклон, поиск таблицы, сборку."""
    img_holder = {"img": pages[0].image if pages else np.zeros((1, 1), np.uint8)}
    monkeypatch.setattr(pipeline, "render", lambda path: [p.image for p in pages])
    monkeypatch.setattr(pipeline, "prepare", lambda i, raw, watch=None: pages[i - 1])
    monkeypatch.setattr(pipeline, "classify", lambda page: None)
    monkeypatch.setattr(pipeline, "near_kind", lambda page: None)
    monkeypatch.setattr(pipeline, "find_table",
                        lambda page, min_roles=0, watch=None: tables_by_page.get(page.number))
    monkeypatch.setattr(pipeline, "assemble_materials", lambda tables, report: [])
    monkeypatch.setattr(pipeline, "assemble_works", lambda tables, report: [])
    monkeypatch.setattr(pipeline, "read_drawing", lambda page: [])
    return img_holder


def test_run_gives_the_interface_every_page_image_and_kind(monkeypatch):
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "spec", img), _FakePage(2, "other", img), _FakePage(3, "vor", img)]
    _stub(monkeypatch, pages, {1: _FakeTable(1, [0, 4], [0, 6]), 3: _FakeTable(3, [0, 4], [0, 6])})

    keep = {}
    result = pipeline.run("документ.pdf", keep=keep)

    # все листы (включая «не таблицу») — для просмотра; сетки — только у страниц с таблицей
    assert keep["pages"] == {1: (img, "spec"), 2: (img, "other"), 3: (img, "vor")}
    assert keep["tables"] == {1: ([0, 4], [0, 6]), 3: ([0, 4], [0, 6])}
    assert result == {"materials": [], "works": [], "_report": [], "_crosscheck": EMPTY_CHECK}


def test_run_tables_hold_only_pages_that_have_a_table(monkeypatch):
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "spec", img), _FakePage(2, "other", img)]
    # у второго листа таблицы нет: find_table возвращает None
    _stub(monkeypatch, pages, {1: _FakeTable(1, [0, 4], [0, 6]), 2: None})

    keep = {}
    pipeline.run("документ.pdf", keep=keep)

    assert set(keep["tables"]) == {1}  # лист «other» в сетки не попал


def test_run_progress_reports_stage_done_total(monkeypatch):
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "spec", img), _FakePage(2, "vor", img)]
    _stub(monkeypatch, pages, {1: _FakeTable(1, [0, 4], [0, 6]), 2: _FakeTable(2, [0, 4], [0, 6])})

    calls = []
    pipeline.run("документ.pdf", progress=lambda stage, done, total: calls.append((stage, done, total)))

    # первый и последний этапы — рендер и сборка; между ними — по листу и по таблице на каждый
    assert calls[0] == ("Рендер листов", 0, 1)
    assert not any(s.startswith("Чертёж") for s, _, _ in calls)  # листов без таблицы нет
    assert calls[-1] == ("Сборка ответа", 0, 1)
    assert any(s.startswith("Лист") for s, _, _ in calls)
    assert any(s.startswith("Таблица") for s, _, _ in calls)
    # на каждый из двух листов — по одному шагу «Лист i из 2»
    assert sum(1 for s, _, _ in calls if s.startswith("Лист")) == 2
    assert sum(1 for s, _, _ in calls if s.startswith("Таблица")) == 2


def test_run_works_without_progress_or_keep(monkeypatch):
    # прогресс и keep — необязательные: без них run() всё равно возвращает ответ
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "spec", img)]
    _stub(monkeypatch, pages, {1: _FakeTable(1, [0, 4], [0, 6])})
    assert pipeline.run("документ.pdf") == {"materials": [], "works": [], "_report": [], "_crosscheck": EMPTY_CHECK}


def test_run_reads_drawings_only_on_pages_without_table(monkeypatch):
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "other", img), _FakePage(2, "vor", img), _FakePage(3, "other", img)]
    _stub(monkeypatch, pages, {2: _FakeTable(2, [0, 4], [0, 6])})
    seen = []
    monkeypatch.setattr(pipeline, "read_drawing", lambda page: seen.append(page.number) or [])
    calls = []
    result = pipeline.run("документ.pdf", progress=lambda stage, done, total: calls.append(stage))
    assert seen == [1, 3]
    assert [s for s in calls if s.startswith("Чертёж")] == ["Чертёж на листе 1: надписи", "Чертёж на листе 3: надписи"]
    assert "_crosscheck" in result and pipeline.public(result) == {"materials": [], "works": []}


# ---------- лист, шапке которого не хватило одной графы ----------

def test_run_checks_near_miss_page_by_header_cells(monkeypatch):
    # детектор не нашёл одну надпись шапки: лист проверяется по ячейкам шапки (min_roles)
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "other", img), _FakePage(2, "other", img)]
    _stub(monkeypatch, pages, {})
    monkeypatch.setattr(pipeline, "near_kind", lambda page: "vor")
    asked = []

    def find(page, min_roles=0, watch=None):
        asked.append((page.number, page.kind, min_roles))
        return _FakeTable(1, [0, 4], [0, 6]) if page.number == 1 else None

    monkeypatch.setattr(pipeline, "find_table", find)
    seen = []
    monkeypatch.setattr(pipeline, "read_drawing", lambda page: seen.append(page.number) or [])
    keep = {}
    pipeline.run("документ.pdf", keep=keep)
    assert asked == [(1, "vor", pipeline.MIN_COLUMNS), (2, "vor", pipeline.MIN_COLUMNS)]
    assert keep["pages"][1][1] == "vor" and set(keep["tables"]) == {1}
    assert keep["pages"][2][1] == "other" and seen == [2]  # шапка не подтвердилась — это чертёж


# ---------- run(): watch (подробный ход разбора для интерфейса) ----------

def test_run_watch_reports_steps_pages_and_leaves_result_unchanged(monkeypatch):
    img = np.zeros((6, 4), np.uint8)
    pages = [_FakePage(1, "other", img), _FakePage(2, "vor", img)]
    for p in pages:
        p.lines = []
    _stub(monkeypatch, pages, {2: _FakeTable(2, [0, 4], [0, 6])})
    events = []
    result = pipeline.run("документ.pdf", watch=events.append)

    assert [(e["step"], e["of"]) for e in events if e["t"] == "step"] == [
        ("open", 1), ("read", 2), ("tables", 1), ("drawings", 1), ("assemble", 1)]
    assert [(e["step"], e["page"]) for e in events if e["t"] == "page"] == [
        ("read", 1), ("read", 2), ("tables", 2), ("drawings", 1)]
    # все листы видны до начала чтения; тип листа известен сразу после распознавания
    assert [e["page"] for e in events if e["t"] == "raw"] == [1, 2]
    assert [(e["page"], e["kind"]) for e in events if e["t"] == "lines"] == [(1, "other"), (2, "vor")]
    assert [e["page"] for e in events if e["t"] == "labels"] == [1]
    assert result == pipeline.run("документ.pdf")


def test_run_watch_shows_row_cells_as_plain_text_with_clean_units(monkeypatch):
    from smetchik.tables import Cell

    img = np.zeros((6, 4), np.uint8)
    page = _FakePage(1, "vor", img)
    page.lines = []
    _stub(monkeypatch, [page], {})

    def find(page, min_roles=0, watch=None):
        watch({"t": "row", "page": 1, "row": 2, "cells": {
            "name": Cell(text="Устройство\nпостели"), "unit": Cell(text="шт./м", sup="2"), "qty": Cell(text="8/2")}})
        return _FakeTable(1, [0, 4], [0, 6])

    monkeypatch.setattr(pipeline, "find_table", find)
    events = []
    pipeline.run("документ.pdf", watch=events.append)
    assert [e for e in events if e["t"] == "row"] == [
        {"t": "row", "page": 1, "row": 2, "name": "Устройство постели", "mark": "", "unit": "шт/м2", "qty": "8/2"}]
