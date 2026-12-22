"""Проверка start-windows.bat на настоящей Windows — так, как его откроет человек со скачанным архивом.

Папка — «smetchik-vok-main (1)» из zip, внутри «Загрузок» с кириллицей в пути; профиль пользователя и
временная папка тоже с кириллицей; ни uv, ни Python, ни Tesseract не видно. Команда та же, какую
Проводник выполняет по двойному щелчку. Запускается в GitHub Actions (.github/workflows/windows.yml).
"""
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"
HOME = Path("C:/Пользователи/Иван")
APP = HOME / "Загрузки" / "smetchik-vok-main (1)"
PYTHON = APP / ".venv" / "Scripts" / "python.exe"
DOC = "ВОЛС_вдоль_дороги_М-12"  # вымышленный документ из tools/make_synthetic.py; на macOS оценка 1.0
MIN_SCORE = 0.97


def clean_env() -> dict:
    """Окружение без инструментов сборочной машины: в PATH только сама Windows."""
    win = os.environ["SYSTEMROOT"]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("UV_", "PYTHON", "PIP_", "TESS"))}
    # с этими признаками onnxruntime сам молчит, и проверка внешних соединений ничего бы не проверяла
    for k in ("CI", "GITHUB_ACTIONS"):
        env.pop(k, None)
    env["PATH"] = f"{win}\\System32;{win};{win}\\System32\\Wbem;{win}\\System32\\WindowsPowerShell\\v1.0"
    dirs = {"USERPROFILE": HOME, "APPDATA": HOME / "AppData/Roaming", "LOCALAPPDATA": HOME / "AppData/Local",
            "TEMP": HOME / "AppData/Local/Temp", "TMP": HOME / "AppData/Local/Temp"}
    for k, d in dirs.items():
        d.mkdir(parents=True, exist_ok=True)
        env[k] = str(d)
    env["UV_PYTHON_PREFERENCE"] = "only-managed"  # Python сборочной машины виден uv через реестр
    env["PYTHONUNBUFFERED"] = "1"  # вывод ui.py сразу попадает в журнал
    for tool in ("uv", "tesseract", "python"):
        assert not shutil.which(tool, path=env["PATH"]), f"{tool} не должен быть виден"
    return env


def launch(env: dict, log: Path) -> subprocess.Popen:
    """Двойной щелчок: cmd /c ""путь" параметры", текущая папка — чужая."""
    with log.open("wb") as out:
        return subprocess.Popen(f'cmd.exe /d /c ""{APP / "start-windows.bat"}" --no-browser --port {PORT}"',
                                cwd="C:\\", env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)


def show(title: str, log: Path) -> str:
    text = log.read_bytes().decode("utf-8")  # не UTF-8 — значит, русский текст на экране испорчен
    print(f"\n===== {title}\n{text}\n=====")
    return text


def wait_ready(proc: subprocess.Popen, log: Path, limit: float) -> float:
    start = time.time()
    while time.time() - start < limit:
        try:
            urllib.request.urlopen(URL, timeout=2).read()
            return time.time() - start
        except (urllib.error.URLError, OSError):
            if proc.poll() is not None:
                break
            time.sleep(1)
    show("не запустился", log)
    raise SystemExit(f"сервер не ответил, код {proc.poll()}")


def stop(proc: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], check=True, capture_output=True)
    proc.wait()


def connections() -> set[str]:
    """Внешние адреса, с которыми сейчас соединён процесс, слушающий порт Сметчика."""
    rows = [r.split() for r in subprocess.run(["netstat", "-ano"], capture_output=True, text=True, check=True)
            .stdout.splitlines() if r.split()[:1] == ["TCP"]]
    pids = {r[4] for r in rows if r[1] == f"127.0.0.1:{PORT}" and r[3] == "LISTENING"}
    assert pids, "не найден процесс Сметчика"
    return {r[2] for r in rows if r[4] in pids and not r[2].startswith(("127.0.0.1:", "0.0.0.0:", "[::"))}


def py(env: dict, *args) -> str:
    r = subprocess.run([str(PYTHON), *map(str, args)], cwd=APP, env={**env, "PYTHONUTF8": "1"},
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
    print(r.stdout)
    assert r.returncode == 0, f"код {r.returncode}: {args}"
    return r.stdout


def main() -> None:
    env = clean_env()
    # тот же zip, что отдаёт GitHub: с окончаниями строк по .gitattributes
    subprocess.run(["git", "archive", "--format=zip", "-o", "C:/smetchik.zip", "HEAD"], check=True)
    shutil.unpack_archive("C:/smetchik.zip", APP)

    log = Path("C:/first.log")
    proc = launch(env, log)
    took = wait_ready(proc, log, 900)
    text = show(f"первый запуск, {took:.0f} с", log)
    assert "Первый запуск: скачиваю установщик uv." in text
    assert "Первый запуск: ставлю Python и библиотеки" in text
    assert "Не закрывайте это окно" in text
    assert (APP / ".uv" / "uv.exe").is_file()

    log2 = Path("C:/second.log")
    second = launch(env, log2)
    second.wait(60)
    assert "Сметчик уже запущен" in show("второй щелчок при работающем", log2) and second.returncode == 0

    # документ с эталоном: шрифт тот же Arial, но из папки Windows
    py(env, "-c", "import sys; sys.path.insert(0, 'tools'); import make_synthetic as m; f = 'C:/Windows/Fonts/'; "
                  "m.FONTS['arial'] = ((f + 'ariali.ttf', 0), (f + 'arialbi.ttf', 0), False); m.set_font('arial'); "
                  "sys.argv = ['', 'syn']; m.main()")
    pdf = (APP / "syn" / f"{DOC}.pdf").read_bytes()
    with urllib.request.urlopen(urllib.request.Request(f"{URL}/api/jobs", data=pdf, method="POST")) as r:
        job = f"{URL}/api/jobs/{json.load(r)['id']}"
    deadline, outside = time.time() + 600, set()
    while (state := json.load(urllib.request.urlopen(job)))["status"] not in ("done", "error"):
        assert time.time() < deadline, f"разбор не закончился: {state['stage']}"
        outside |= connections()
        time.sleep(1)
    assert state["status"] == "done", state["error"]
    print(f"разбор за {state['elapsed']} с, внешние соединения: {outside or 'нет'}")
    assert not outside, "во время разбора Сметчик выходил в сеть"
    (APP / "syn" / "answer.json").write_text(json.dumps(state["result"], ensure_ascii=False), encoding="utf-8")
    out = py(env, "tools/local_score.py", "syn/answer.json", f"syn/{DOC}.gold.json", "-v")
    assert float(out.split("score")[-1]) >= MIN_SCORE
    assert urllib.request.urlopen(f"{job}/result.xlsx").read(2) == b"PK"
    left = list(Path(env["TEMP"]).glob("smetchik-*.pdf"))
    assert not left, f"загруженный документ остался во временной папке: {left}"
    stop(proc)

    log3 = Path("C:/offline.log")
    proc = launch({**env, "UV_OFFLINE": "1"}, log3)
    took = wait_ready(proc, log3, 120)
    assert "Первый запуск" not in show(f"запуск без сети, {took:.0f} с", log3)
    stop(proc)

    # чтение чисел пакетом tesserocr из папки с кириллицей в пути
    subprocess.run([str(APP / ".uv" / "uv.exe"), "pip", "install", "-q", "--python", str(PYTHON),
                    "-r", "requirements-dev.txt"], cwd=APP, env=env, check=True)
    assert "skipped" not in py(env, "-m", "pytest", "-q", "tests/test_ocr.py")
    print("\nВсё работает.")


if __name__ == "__main__":
    main()
