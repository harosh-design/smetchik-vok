"""Запасное чтение чисел Tesseract'ом: системная программа и пакет tesserocr."""
import subprocess
import sys

import cv2
import numpy as np
import pytest

from smetchik import ocr


@pytest.mark.parametrize("text", ["127", "38,5", "4060"])
def test_digits_without_tesseract_program(monkeypatch, text):
    """Программы tesseract в системе нет (Windows, macOS без Homebrew) — числа читает tesserocr."""
    pytest.importorskip("tesserocr")
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    img = np.full((70, 260), 255, np.uint8)
    cv2.putText(img, text, (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3, cv2.LINE_AA)
    assert ocr.tesseract_digits(img, "0123456789,.") == text


def test_onnxruntime_events_are_off_before_models_load(monkeypatch):
    """События onnxruntime в журнал Windows выключаются раньше, чем загружаются модели."""
    import onnxruntime
    import rapidocr

    calls = []
    monkeypatch.setattr(onnxruntime, "disable_telemetry_events", lambda: calls.append("off"))
    monkeypatch.setattr(rapidocr, "RapidOCR", lambda **kw: calls.append("models"))
    ocr.rapid_engine.__wrapped__()
    assert calls == ["off", "models"]


@pytest.mark.parametrize("entry", ["import ui", "import solve, smetchik.pipeline"])
def test_onnxruntime_telemetry_is_off_before_import(entry):
    """Статистика onnxruntime выключается, пока он ещё не загружен: иначе он соединяется с Microsoft."""
    code = f"{entry}; import os, sys; print('onnxruntime' in sys.modules, os.environ.get('ORT_DISABLE_TELEMETRY'))"
    out = subprocess.run([sys.executable, "-c", code], cwd=ocr.MODELS.parent, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "1"]
