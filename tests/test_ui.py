"""Локальный интерфейс: HTTP-обработчики (загрузка, опрос, лист-источник, скачивание) и
обработка задания (конвейер → превью-листы → ответ).

Движок OCR подменяется заглушкой: обработчики и worker гоняются без тяжёлого распознавания,
без сети и без реального документа. Сервер поднимается на случайном порту в фоновом потоке.
"""
import io
import json
import os
import queue
import tempfile
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pytest
from openpyxl import load_workbook

import ui


# ---------- заглушки, клиент и фикстуры ----------

def _install_run(monkeypatch, result=None, pages=None, tables=None, error=None):
    """Подменяет ui.run управляемой заглушкой: отдаёт готовый ответ, раскладывает листы/сетки
    в keep и (если задан error) падает на середине обработки."""
    def run(path, progress=None, keep=None, watch=None):
        if progress:
            progress("Лист 1 из 1", 0, 1)
        if error is not None:
            raise error
        if keep is not None:
            keep["pages"] = pages if pages is not None else {}
            keep["tables"] = tables if tables is not None else {}
        return result if result is not None else {"materials": [], "works": [], "_report": []}

    monkeypatch.setattr(ui, "run", run)
    return run


class _Client:
    """Тонкий клиент поверх HTTPConnection: произвольный метод, путь, тело и заголовки."""

    def __init__(self, port):
        self.port = port
        self.headers = {}  # заголовки последнего ответа

    def _call(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            self.headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp.read()
        finally:
            conn.close()

    def get(self, path):
        return self._call("GET", path)

    def post(self, path, body=b"", headers=None):
        return self._call("POST", path, body=body, headers=headers or {})

    def upload(self, body=b"%PDF-1.4\n%%EOF", filename=None):
        """Отправляет PDF; возвращает (код, id задания) либо (код, текст ошибки)."""
        headers = {}
        if filename is not None:
            headers["X-Filename"] = quote(filename, safe="")
        code, raw = self.post("/api/jobs", body=body, headers=headers)
        return code, (json.loads(raw).get("id") if code == 201 else json.loads(raw))


def _state(srv, jid):
    """Возвращает (код, исходные байты) состояния задания — тест сам разбирает JSON."""
    return srv.get(f"/api/jobs/{jid}")


@pytest.fixture
def srv():
    """Чистое состояние jobs/queue и HTTP-сервер на случайном порту."""
    old_jobs, old_work = ui.JOBS, ui.WORK
    ui.JOBS, ui.WORK = {}, queue.Queue()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield _Client(port)
    finally:
        server.shutdown()
        server.server_close()
        for job in ui.JOBS.values():  # загруженные в тестах файлы не обрабатывались — убираем сами
            if job.get("path", "").startswith(tempfile.gettempdir()):
                Path(job["path"]).unlink(missing_ok=True)
        ui.JOBS, ui.WORK = old_jobs, old_work


def _queued(srv, name="тест.pdf", path="/nonexistent/upload.pdf"):
    """Создаёт задание в состоянии «В очереди» (файл не обязателен для GET-опроса)."""
    jid = f"{len(ui.JOBS):032x}"
    ui.JOBS[jid] = {"status": "queued", "name": name, "path": path,
                    "stage": "В очереди", "done": 0, "total": 1}
    return jid, path


# ---------- _quote / _unquote: имя файла ----------

def test_unquote_decodes_percent_encoded_cyrillic():
    assert ui._unquote("%D0%BC%D0%B5%D1%80.pdf") == "мер.pdf"


def test_unquote_takes_basename_only():
    # путь в заголовке — не повод сохранить каталоги; остаётся только имя
    assert ui._unquote("..%2F..%2F%D0%BC%D0%B5%D1%80.pdf") == "мер.pdf"
    assert ui._unquote("a/b/%D0%BC%D0%B5%D1%80.pdf") == "мер.pdf"


def test_unquote_truncates_overly_long_name():
    assert len(ui._unquote(f"{'x' * 300}.pdf")) == 200


def test_unquote_handles_empty_and_spaces():
    # пустая строка → пустое имя; %20 → пробел
    assert ui._unquote("") == ""
    assert ui._unquote("%20") == " "


def test_quote_roundtrips_cyrillic_to_ascii_header():
    # имя файла в заголовке — только ASCII (percent-encoding); обратное преобразование даёт то же имя
    name = "мертвая_.pdf"
    quoted = ui._quote(name)
    assert all(ord(c) < 128 for c in quoted), "заголовок должен быть ASCII"
    assert ui._unquote(quoted) == name


# ---------- POST /api/jobs: загрузка ----------

def test_post_rejects_non_pdf(srv):
    code, body = srv.post("/api/jobs", body=json.dumps({"materials": []}).encode())
    assert code == 400
    assert json.loads(body)["error"].endswith("не PDF")


def test_post_rejects_empty_body(srv):
    code, body = srv.post("/api/jobs", body=b"")
    assert code == 413
    assert "файл пустой" in json.loads(body)["error"]


def test_post_rejects_too_large_body(srv, monkeypatch):
    monkeypatch.setattr(ui, "MAX_UPLOAD", 10)  # порог 10 байт
    code, body = srv.post("/api/jobs", body=b"%PDF-14\n" + b"x" * 100)
    assert code == 413
    assert "файл пустой" in json.loads(body)["error"]


def test_post_rejects_unknown_path(srv):
    code, body = srv.post("/api/nope", body=b"%PDF-")
    assert code == 404


def test_post_pdf_creates_queued_job(srv):
    code, jid = srv.upload()
    assert code == 201
    job = ui.JOBS[jid]
    assert job["status"] == "queued"
    assert job["stage"] == "В очереди"
    assert job["done"] == 0 and job["total"] == 1
    # файл загружен на диск и есть в очереди на обработку
    assert os.path.exists(job["path"])
    assert jid in list(ui.WORK.queue)


def test_post_uses_default_name_without_header(srv):
    srv.upload()
    assert any(j["name"] == "документ.pdf" for j in ui.JOBS.values())


def test_post_takes_filename_from_header(srv):
    srv.upload(filename="мертвая душа.pdf")
    assert any(j["name"] == "мертвая душа.pdf" for j in ui.JOBS.values())


def test_post_percent_encoded_filename_in_header(srv):
    # заголовок X-Filename — percent-encoding; обработчик декодирует
    raw = "тесты(queer).pdf"
    srv.upload(filename=raw)
    assert any(j["name"] == raw for j in ui.JOBS.values())


# ---------- GET /api/jobs/<id>: опрос ----------

def test_get_unknown_job_404(srv):
    code, body = srv.get("/api/jobs/" + "0" * 32)
    assert code == 404
    assert json.loads(body)["error"] == "не найдено"


def test_get_job_state_queued(srv):
    jid, _ = _queued(srv)
    code, body = _state(srv, jid)
    assert code == 200
    state = json.loads(body)
    assert state["status"] == "queued"
    assert state["stage"] == "В очереди"
    assert state["done"] == 0 and state["total"] == 1
    assert state["error"] is None
    assert "result" not in state  # результат ещё нет


def test_queued_job_reports_place_in_queue(srv):
    _, first = srv.upload()
    _, second = srv.upload()
    assert json.loads(_state(srv, second)[1])["stage"] == "В очереди: впереди 1"
    ui.JOBS[first].update(status="running", started=time.time(), stage="Начало разбора")
    assert json.loads(_state(srv, second)[1])["stage"] == "В очереди: впереди 1"
    ui.JOBS[first]["status"] = "done"
    assert json.loads(_state(srv, second)[1])["stage"] == "В очереди"


def test_get_running_job_elapsed_is_live(srv):
    jid, _ = _queued(srv)
    # помечаем как «запущено» с поддельным началом — проверяем, что elapsed считается
    ui.JOBS[jid].update(status="running", started=time.time() - 3)
    code, body = _state(srv, jid)
    state = json.loads(body)
    assert state["status"] == "running"
    assert state["elapsed"] >= 2.5  # поддельные 3 секунды > 2.5
    assert state["done"] == 0 and state["total"] == 1


def test_get_excel_not_ready_yet_409(srv):
    jid, _ = _queued(srv)
    code, body = srv.get(f"/api/jobs/{jid}/result.xlsx")
    assert code == 409
    assert json.loads(body)["error"] == "ещё не готово"


def test_get_page_without_preview_404(srv):
    # у задания без превью (ещё в очереди) листа нет
    jid, _ = _queued(srv)
    code, body = srv.get(f"/api/jobs/{jid}/page/999.jpg")
    assert code == 404
    assert json.loads(body)["error"] == "нет листа"


# ---------- обработка задания: _run_job ----------

def _process(srv, monkeypatch, tmp_path, result=None, pages=None, tables=None, error=None):
    """Создаёт задание с временным файлом, подменяет движок и запускает обработку; возвращает
    обновлённое задание."""
    p = tmp_path / "upload.pdf"
    p.write_bytes(b"%PDF-1.4\n%%EOF")
    jid = f"{len(ui.JOBS):032x}"
    ui.JOBS[jid] = {"status": "queued", "name": "тест.pdf", "path": str(p),
                    "stage": "В очереди", "done": 0, "total": 1}
    _install_run(monkeypatch, result, pages, tables, error)
    ui._run_job(jid)
    return ui.JOBS[jid]


def test_run_job_success_builds_result(srv, monkeypatch, tmp_path):
    result = {
        "materials": [{"page": 1, "name": "Ка", "unit": "шт", "qty": 2, "_rows": [1, 2]}],
        "works": [{"page": 2, "name": "Ра", "unit": "м", "qty": 3, "_rows": [3]}],
        "_report": [{"page": 2, "row": 3, "problem": "не прочитано", "text": "???"}],
    }
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "spec"),
             2: (np.zeros((8, 6, 3), np.uint8), "vor")}
    tables = {1: ([0, 4], [0, 6]), 2: ([0, 3], [0, 5])}
    job = _process(srv, monkeypatch, tmp_path, result=result, pages=pages, tables=tables)

    assert job["status"] == "done"
    # result — для интерфейса: материалы/работы и листы-источники (_rows) сохранены
    assert job["result"]["materials"] == result["materials"]
    assert job["result"]["works"] == result["works"]
    assert job["result"]["report"] == result["_report"]
    assert job["result"]["pages"] == [
        {"n": 1, "kind": "spec", "w": 6, "h": 8, "table": {"xs": [0, 4], "ys": [0, 6]}},
        {"n": 2, "kind": "vor", "w": 6, "h": 8, "table": {"xs": [0, 3], "ys": [0, 5]}},
    ]
    # превью — JPEG-байты каждого листа
    assert job["previews"][1].startswith(b"\xff\xd8")
    assert job["elapsed"] >= 0
    # рабочий файл удалён после обработки
    assert not os.path.exists(job["path"])


def test_run_job_failure_sets_error(srv, monkeypatch, tmp_path):
    job = _process(srv, monkeypatch, tmp_path, error=RuntimeError("OCR failed"))
    assert job["status"] == "error"
    assert "OCR failed" in job["error"]
    assert job["elapsed"] >= 0
    # файл удалён даже при ошибке
    assert not os.path.exists(job["path"])


def test_run_job_page_without_table_has_no_grid(srv, monkeypatch, tmp_path):
    # лист без таблицы: table: None в результате
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "other")}
    job = _process(srv, monkeypatch, tmp_path, pages=pages, tables={})
    assert job["status"] == "done"
    assert job["result"]["pages"][0]["table"] is None


def test_progress_callback_updates_job(srv, monkeypatch, tmp_path):
    # progress() обновляет stage/done/total в задании
    p = tmp_path / "upload.pdf"
    p.write_bytes(b"%PDF-1.4\n%%EOF")
    jid = "0" * 32
    ui.JOBS[jid] = {"status": "queued", "name": "тест.pdf", "path": str(p),
                    "stage": "В очереди", "done": 0, "total": 1}

    def run(path, progress=None, keep=None, watch=None):
        if progress:
            progress("Обработка", 5, 10)
        return {"materials": [], "works": [], "_report": []}

    monkeypatch.setattr(ui, "run", run)
    ui._run_job(jid)

    job = ui.JOBS[jid]
    assert job["stage"] == "Обработка"
    assert job["done"] == 5 and job["total"] == 10


# ---------- HTTP-эндпоинты после обработки ----------

def test_get_done_job_state_includes_result(srv, monkeypatch, tmp_path):
    result = {"materials": [{"page": 1, "name": "К", "unit": "шт", "qty": 1, "_rows": [1]}],
              "works": [], "_report": []}
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "spec")}
    tables = {1: ([0, 4], [0, 6])}
    _process(srv, monkeypatch, tmp_path, result=result, pages=pages, tables=tables)

    jid = next(iter(ui.JOBS))
    code, body = _state(srv, jid)
    assert code == 200
    state = json.loads(body)
    assert state["status"] == "done"
    assert state["result"]["materials"] == result["materials"]
    assert state["result"]["pages"][0]["n"] == 1


def test_download_excel(srv, monkeypatch, tmp_path):
    result = {"materials": [{"page": 1, "name": "К", "unit": "шт", "qty": 1, "_rows": [1]}],
              "works": [], "_report": []}
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "spec")}
    tables = {1: ([0, 4], [0, 6])}
    _process(srv, monkeypatch, tmp_path, result=result, pages=pages, tables=tables)

    jid = next(iter(ui.JOBS))
    code, body = srv.get(f"/api/jobs/{jid}/result.xlsx")
    assert code == 200
    assert srv.headers["content-type"].endswith("spreadsheetml.sheet")
    book = load_workbook(io.BytesIO(body))
    assert book.sheetnames == ["Материалы", "Работы"]
    assert [c.value for c in book["Материалы"][2]] == [1, None, "К", None, "шт", 1]
    # имя файла в заголовке — percent-encoding, берётся из названия загруженного файла
    cd = srv.headers.get("content-disposition", "")
    assert cd.startswith("attachment") and "filename*=UTF-8''" in cd
    assert ui._unquote(cd.split("UTF-8''", 1)[1]) == "тест.xlsx"


def test_answer_json_is_no_longer_served(srv):
    jid, _ = _queued(srv)
    assert srv.get(f"/api/jobs/{jid}/answer.json")[0] == 404


def test_page_image_returns_jpeg(srv, monkeypatch, tmp_path):
    result = {"materials": [], "works": [], "_report": []}
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "spec")}
    tables = {1: ([0, 4], [0, 6])}
    _process(srv, monkeypatch, tmp_path, result=result, pages=pages, tables=tables)

    jid = next(iter(ui.JOBS))
    code, body = srv.get(f"/api/jobs/{jid}/page/1.jpg")
    assert code == 200
    assert body.startswith(b"\xff\xd8")  # JPEG SOI
    assert len(body) > 0


def test_worker_loop_processes_queued_job(srv, monkeypatch, tmp_path):
    """worker() циклически извлекает задания из очереди и обрабатывает их."""
    result = {"materials": [{"page": 1, "name": "Т", "unit": "шт", "qty": 1, "_rows": [1]}],
              "works": [], "_report": []}
    pages = {1: (np.zeros((8, 6, 3), np.uint8), "spec")}
    tables = {1: ([0, 4], [0, 6])}
    _install_run(monkeypatch, result, pages, tables)

    p = tmp_path / "upload.pdf"
    p.write_bytes(b"%PDF-1.4\n%%EOF")
    jid = "0" * 32
    ui.JOBS[jid] = {"status": "queued", "name": "тест.pdf", "path": str(p),
                    "stage": "В очереди", "done": 0, "total": 1}
    ui.WORK.put(jid)

    # запускаем worker в фоне; он обработает задание и вернётся в while True
    threading.Thread(target=ui.worker, daemon=True).start()

    # ждём завершения
    deadline = time.time() + 5
    while time.time() < deadline and ui.JOBS[jid]["status"] not in ("done", "error"):
        time.sleep(0.02)

    job = ui.JOBS[jid]
    assert job["status"] == "done"
    assert job["result"]["materials"] == result["materials"]


# ---------- ход разбора: события и статические файлы ----------

def test_live_events_carry_previews_and_are_polled_by_offset(srv, monkeypatch, tmp_path):
    img = np.zeros((8, 6), np.uint8)

    def run(path, progress=None, keep=None, watch=None):
        keep.update(pages={1: (img, "other")}, tables={})
        watch({"t": "raw", "page": 1, "image": img})
        watch({"t": "upright", "page": 1, "quarter": 2, "angle": 0.5, "image": img})
        watch({"t": "row", "page": 1, "row": 2, "name": "Кабель"})
        # листы видны ещё до конца разбора
        assert srv.get(f"/api/jobs/{jid}/page/1.raw.jpg")[1].startswith(b"\xff\xd8")
        assert srv.get(f"/api/jobs/{jid}/page/1.thumb.jpg")[1].startswith(b"\xff\xd8")
        assert srv.get(f"/api/jobs/{jid}/page/1.jpg")[1].startswith(b"\xff\xd8")
        return {"materials": [], "works": [], "_report": []}

    monkeypatch.setattr(ui, "run", run)
    jid, _ = _queued(srv)
    ui._run_job(jid)
    assert ui.JOBS[jid]["status"] == "done", ui.JOBS[jid].get("error")

    state = json.loads(srv.get(f"/api/jobs/{jid}?since=0")[1])
    assert [e["t"] for e in state["events"]] == ["raw", "upright", "row"]
    assert state["events"][0]["w"] == 6 and state["events"][0]["h"] == 8
    assert all("image" not in e and e["at"] >= 0 for e in state["events"])
    assert [e["t"] for e in json.loads(srv.get(f"/api/jobs/{jid}?since=2")[1])["events"]] == ["row"]
    # без since события не отдаются — обычный опрос остаётся лёгким
    assert "events" not in json.loads(srv.get(f"/api/jobs/{jid}")[1])


def test_page_focus_spans_answer_columns(srv, monkeypatch):
    img = np.zeros((8, 60), np.uint8)

    def run(path, progress=None, keep=None, watch=None):
        watch({"t": "table", "page": 1, "kind": "vor", "xs": [5, 20, 30, 40, 55], "ys": [0, 6], "header": 1,
               "roles": {"name": 0, "unit": 1, "qty": 2, "note": 3}})
        keep.update(pages={1: (img, "vor")}, tables={1: ([5, 20, 30, 40, 55], [0, 6])})
        return {"materials": [], "works": [], "_report": []}

    monkeypatch.setattr(ui, "run", run)
    jid, _ = _queued(srv)
    ui._run_job(jid)
    assert ui.JOBS[jid]["result"]["pages"][0]["focus"] == [5, 40]  # до правого края графы количества


def test_queued_job_has_no_events_yet(srv):
    jid, _ = _queued(srv)
    assert json.loads(srv.get(f"/api/jobs/{jid}?since=0")[1])["events"] == []


@pytest.mark.parametrize("path, ctype", [("/", "text/html"), ("/style.css", "text/css"),
                                         ("/app.js", "text/javascript"), ("/golos-text.woff2", "font/woff2"),
                                         ("/pryanik-serif-logo.woff2", "font/woff2")])
def test_static_files_are_served(srv, path, ctype):
    code, body = srv.get(path)
    assert code == 200 and body
    assert srv.headers["content-type"].startswith(ctype)


def test_only_listed_static_files_are_served(srv):
    for path in ("/ui.py", "/../ui.py", "/golos-text-OFL.txt", "/style.css/../index.html"):
        assert srv.get(path)[0] == 404


# ---------- повторный запуск ----------

def test_second_launch_opens_running_server(srv, monkeypatch, capsys):
    """Второй двойной щелчок по файлу запуска: открыть уже работающий Сметчик, а не падать на занятом порту."""
    opened = []
    monkeypatch.setattr(ui.webbrowser, "open", opened.append)
    monkeypatch.setattr("sys.argv", ["ui.py", "--port", str(srv.port)])
    assert ui.main() == 0
    assert opened == [f"http://127.0.0.1:{srv.port}"]
    assert "уже запущен" in capsys.readouterr().out


def test_already_running_ignores_other_programs():
    """Порт свободен или на нём чужой сервер — это не Сметчик."""
    from http.server import BaseHTTPRequestHandler

    other = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = other.server_address[1]
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert not ui.already_running(port)
    finally:
        other.shutdown()
        other.server_close()
    assert not ui.already_running(port)
