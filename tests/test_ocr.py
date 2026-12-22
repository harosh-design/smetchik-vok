"""Запасное чтение чисел Tesseract'ом: системная программа и пакет tesserocr."""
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
