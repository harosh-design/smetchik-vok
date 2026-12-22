"""Простой локальный интерфейс: загрузить PDF → увидеть материалы и работы, лист-источник каждой
строки, непрочитанное; скачать результат в Excel.

  .venv/bin/python ui.py            → http://127.0.0.1:8765

Сервер слушает только 127.0.0.1, документ обрабатывается на этой машине тем же конвейером, что и
solve.py; наружу ничего не уходит. Только стандартная библиотека Python.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import tempfile
import threading
import time
import uuid
import webbrowser
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

from smetchik.export import to_xlsx
from smetchik.pipeline import run

ROOT = Path(__file__).resolve().parent
UI = ROOT / "smetchik" / "ui"
STATIC = {  # адрес → (файл, тип); других файлов сервер не отдаёт
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/golos-text.woff2": ("golos-text.woff2", "font/woff2"),
    "/pryanik-serif-logo.woff2": ("pryanik-serif-logo.woff2", "font/woff2"),
}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD = 300 * 1024 * 1024
PREVIEW_WIDTH = 2400  # ширина превью листа, px: при увеличении должен читаться мелкий текст
RAW_WIDTH = 1200      # лист до выпрямления — виден пару секунд, пока идёт разбор
THUMB_WIDTH = 160     # миниатюра в списке листов

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
WORK: "queue.Queue[str]" = queue.Queue()


def _previews(img, width: int) -> tuple[bytes, bytes]:
    """JPEG листа шириной не больше width и его миниатюра (из уже уменьшенного — так быстрее)."""
    out = []
    for w in (width, THUMB_WIDTH):
        scale = min(1.0, w / img.shape[1])
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        out.append(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes())
    return out[0], out[1]


def _run_job(jid: str) -> None:
    """Обработать одно задание: конвейер → превью-листы → ответ. Ошибка не роняет сервер."""
    job = JOBS[jid]
    previews: dict[int, bytes] = {}
    thumbs: dict[int, bytes] = {}
    raws: dict[int, bytes] = {}
    events: list[dict] = []
    focus: dict[int, list[int]] = {}
    job.update(status="running", started=time.time(), stage="Начало разбора",
               previews=previews, thumbs=thumbs, raws=raws, events=events)

    def progress(stage: str, done: int, total: int) -> None:
        job.update(stage=stage, done=done, total=total)

    def watch(event: dict) -> None:
        """Событие разбора → список для опроса; изображения листов — сразу в превью."""
        img = event.pop("image", None)
        if img is not None:
            n = event["page"]
            event["h"], event["w"] = img.shape[:2]
            if event["t"] == "raw":
                raws[n], thumbs[n] = _previews(img, RAW_WIDTH)
            else:
                previews[n], thumbs[n] = _previews(img, PREVIEW_WIDTH)
        if event["t"] == "table" and "qty" in event["roles"]:
            # графы ответа — от левого края таблицы до количества: по ним лист приближается к строке
            focus[event["page"]] = [event["xs"][0], event["xs"][event["roles"]["qty"] + 1]]
        event["at"] = round(time.time() - job["started"], 2)
        events.append(event)

    keep: dict = {}
    try:
        full = run(job["path"], progress=progress, keep=keep, watch=watch)
        pages = []
        for n, (img, kind) in sorted(keep["pages"].items()):
            h, w = img.shape[:2]
            if n not in previews:
                previews[n], thumbs[n] = _previews(img, PREVIEW_WIDTH)
            xs, ys = keep["tables"].get(n, (None, None))
            pages.append({"n": n, "kind": kind, "w": w, "h": h,
                          "table": {"xs": xs, "ys": ys} if xs else None})
            if n in focus:
                pages[-1]["focus"] = focus[n]
        job.update(status="done", result={
            "materials": full["materials"], "works": full["works"],
            "report": full.get("_report", []), "pages": pages,
            "checks": (full.get("_crosscheck") or {}).get("checks", []),
        })
        raws.clear()  # исходный вид листов нужен только во время разбора
    except Exception as e:  # показываем ошибку в интерфейсе, сервер продолжает работать
        job.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        job["elapsed"] = round(time.time() - job["started"], 1)
        try:
            os.unlink(job["path"])
        except OSError:
            pass


def worker() -> None:
    """Задания выполняются по одному: движок OCR один на процесс."""
    while True:
        _run_job(WORK.get())


class Handler(BaseHTTPRequestHandler):
    server_version = "smetchik-ui"

    def log_message(self, fmt, *args):  # без шума в консоли
        pass

    def send(self, code: int, body: bytes, ctype: str, extra: dict | None = None, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code: int = 200, extra: dict | None = None) -> None:
        self.send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", extra)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.send(200, (UI / name).read_bytes(), ctype)
        m = re.fullmatch(r"/api/jobs/([0-9a-f]{32})(?:/(result\.xlsx|page/(\d+)(\.raw|\.thumb)?\.jpg))?", path)
        if not m or m.group(1) not in JOBS:
            return self.send_json({"error": "не найдено"}, 404)
        job = JOBS[m.group(1)]
        if m.group(2) == "result.xlsx":
            if job["status"] != "done":
                return self.send_json({"error": "ещё не готово"}, 409)
            name = Path(job["name"]).stem + ".xlsx"
            body = to_xlsx(job["result"])
            return self.send(200, body, XLSX, {
                "Content-Disposition": f"attachment; filename*=UTF-8''{_quote(name)}"})
        if m.group(3):
            shelf = {".raw": "raws", ".thumb": "thumbs"}.get(m.group(4), "previews")
            img = job.get(shelf, {}).get(int(m.group(3)))
            if not img:
                return self.send_json({"error": "нет листа"}, 404)
            # изображение по своему адресу не меняется (миниатюра выпрямленного листа — с «?upright»)
            return self.send(200, img, "image/jpeg", cache="private, max-age=86400")
        state = {k: job.get(k) for k in ("status", "name", "stage", "done", "total", "error", "elapsed")}
        if job["status"] == "queued":
            with LOCK:
                ahead = sum(1 for j in JOBS.values() if j["status"] == "running"
                            or (j["status"] == "queued" and j.get("seq", 0) < job.get("seq", 0)))
            state["stage"] = f"В очереди: впереди {ahead}" if ahead else "В очереди"
        if job["status"] == "running":
            state["elapsed"] = round(time.time() - job["started"], 1)
        if job["status"] == "done":
            state["result"] = job["result"]
        # ?since=N — ещё и события разбора, начиная с N-го (ход работы на экране)
        if since := re.fullmatch(r"since=(\d+)", query):
            state["events"] = job.get("events", [])[int(since.group(1)):]
        return self.send_json(state)

    def do_POST(self):
        if self.path != "/api/jobs":
            return self.send_json({"error": "не найдено"}, 404)
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= MAX_UPLOAD:
            return self.send_json({"error": "файл пустой или больше 300 МБ"}, 413)
        data = self.rfile.read(size)
        if not data.startswith(b"%PDF"):
            return self.send_json({"error": "это не PDF"}, 400)
        fd, path = tempfile.mkstemp(suffix=".pdf", prefix="smetchik-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        jid = uuid.uuid4().hex
        name = _unquote(self.headers.get("X-Filename") or "документ.pdf")
        with LOCK:
            JOBS[jid] = {"status": "queued", "name": name, "path": path, "stage": "В очереди",
                         "done": 0, "total": 1, "seq": len(JOBS)}
        WORK.put(jid)
        return self.send_json({"id": jid}, 201)


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s)


def _unquote(s: str) -> str:
    from urllib.parse import unquote
    return Path(unquote(s)).name[:200]


def already_running(port: int) -> bool:
    """На этом порту уже отвечает Сметчик (второй двойной щелчок по файлу запуска)."""
    conn = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/")
        return (conn.getresponse().getheader("Server") or "").startswith(Handler.server_version)
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    if already_running(a.port):
        print(f"Сметчик уже запущен: {url}")
        if not a.no_browser:
            webbrowser.open(url)
        return 0
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError as e:
        print(f"Порт {a.port} занят другой программой, укажите свободный: --port 9000  ({e})")
        return 1
    threading.Thread(target=worker, daemon=True).start()
    print(f"Сметчик: {url}  (Ctrl+C — выход)")
    if not a.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
