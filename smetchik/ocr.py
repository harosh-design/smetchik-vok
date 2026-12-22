"""Локальные движки OCR. Модели берутся только из каталога models/, сеть не используется."""
from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

import numpy as np

MODELS = Path(__file__).resolve().parent.parent / "models"
TESSDATA = MODELS / "tessdata"
RAPID = MODELS / "rapidocr"


@lru_cache(maxsize=1)
def rapid_engine():
    import onnxruntime
    from rapidocr import LangRec, OCRVersion, RapidOCR

    # на Windows onnxruntime пишет события в журнал системы, а та может передать их в Microsoft;
    # переменная ORT_DISABLE_TELEMETRY (см. __init__.py) на журнал не действует
    onnxruntime.disable_telemetry_events()

    paths = {
        "det": RAPID / "PP-OCRv6_det_small.onnx",
        "cls": RAPID / "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "rec": RAPID / "eslav_PP-OCRv5_rec_mobile.onnx",
    }
    missing = [str(p) for p in paths.values() if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"нет моделей OCR: {missing}")
    return RapidOCR(params={
        "Global.log_level": "error",
        "EngineConfig.onnxruntime.intra_op_num_threads": 4,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Det.model_path": str(paths["det"]),
        "Cls.model_path": str(paths["cls"]),
        "Rec.model_path": str(paths["rec"]),
        "Rec.lang_type": LangRec.ESLAV,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
    })


def _rgb(img: np.ndarray) -> np.ndarray:
    return np.stack([img] * 3, axis=-1) if img.ndim == 2 else img


def rapid(img: np.ndarray, det: bool, cls: bool, rec: bool):
    """Единственная точка вызова RapidOCR. Флаги передаются всегда: движок запоминает их
    между вызовами, и без явной передачи результат зависел бы от предыдущего вызова."""
    return rapid_engine()(_rgb(img), use_det=det, use_cls=cls, use_rec=rec)


def rec_probs(img: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Распознаватель на одной строке текста: вероятности символов по кадрам (T×V) и алфавит
    модели (0 — пустой символ CTC). RapidOCR оставляет от них только самый вероятный символ
    кадра, а нам нужны и вторые варианты — для подбора слова по словарю (см. decode.py).
    Подготовка изображения та же, что у RapidOCR при det=False, cls=False: жадный разбор
    этих вероятностей даёт ровно его текст и оценку."""
    eng = rapid_engine()
    img, _ = eng.preprocess_img(eng.load_img(_rgb(img)))
    rec = eng._load_rec_model()
    h, w = img.shape[:2]
    _, H, W = rec.rec_image_shape
    norm = rec.resize_norm_img(img, max(W / H, w / h))
    probs = rec.session(norm[np.newaxis].astype(np.float32))[0]
    return probs, rec.postprocess_op.character


@lru_cache(maxsize=1)
def tesseract_api():
    """Tesseract из пакета tesserocr: для Windows и macOS, где программа tesseract не установлена."""
    from tesserocr import OEM, PSM, PyTessBaseAPI

    try:
        # на Windows Tesseract не открывает путь с кириллицей («C:\\Users\\Иван»), а относительный — латиница
        path = os.path.relpath(TESSDATA)
    except ValueError:  # папка запуска на другом диске
        path = str(TESSDATA)
    return PyTessBaseAPI(path=path, lang="eng", psm=PSM.SINGLE_LINE, oem=OEM.LSTM_ONLY)


def tesseract_digits(img: np.ndarray, whitelist: str) -> str:
    """Одна строка Tesseract'ом (модель eng) только из знаков whitelist — запасной путь для чисел."""
    if not shutil.which("tesseract"):
        from PIL import Image

        api = tesseract_api()
        api.SetVariable("tessedit_char_whitelist", whitelist)
        api.SetImage(Image.fromarray(img))
        return api.GetUTF8Text().strip()

    import pytesseract

    os.environ["TESSDATA_PREFIX"] = str(TESSDATA)
    cfg = f"--psm 7 --oem 1 -c tessedit_char_whitelist={whitelist}"
    return pytesseract.image_to_string(img, lang="eng", config=cfg).strip()
