"""Подготовка листов: рендер, поворот (0/90/180/270), устранение наклона, OCR строк текста."""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
import pypdfium2 as pdfium

from .ctc import Lattice
from .ocr import rapid, rec_probs

DPI = 300
ORIENT_SAMPLES = 12  # сколько самых крупных строк текста проверяем при выборе поворота
MAX_SKEW_DEG = 5.0
SKEW_SCALE = 0.4  # наклон меряем на уменьшенном листе: точности хватает, а Хаф в разы быстрее


@dataclass
class Line:
    """Строка текста, найденная детектором; координаты — в выпрямленном листе."""
    box: np.ndarray  # 4x2: левый верх, правый верх, правый низ, левый низ
    text: str
    score: float

    @property
    def x0(self): return float(self.box[:, 0].min())
    @property
    def x1(self): return float(self.box[:, 0].max())
    @property
    def y0(self): return float(self.box[:, 1].min())
    @property
    def y1(self): return float(self.box[:, 1].max())
    @property
    def cx(self): return (self.x0 + self.x1) / 2
    @property
    def cy(self): return (self.y0 + self.y1) / 2


@dataclass
class Page:
    number: int  # с 1
    image: np.ndarray  # выпрямленный лист, оттенки серого
    lines: list[Line] = field(default_factory=list)
    kind: str = "other"  # vor | spec | other


def render(pdf_path: str, dpi: int = DPI) -> list[np.ndarray]:
    pdf = pdfium.PdfDocument(pdf_path)
    try:
        return [np.asarray(p.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")) for p in pdf]
    finally:
        pdf.close()


def detect(img: np.ndarray) -> np.ndarray:
    r = rapid(img, det=True, cls=False, rec=False)
    return np.zeros((0, 4, 2)) if r.boxes is None else np.asarray(r.boxes, dtype=np.float32)


def read_lattice(crop: np.ndarray) -> Lattice:
    """Строка текста: вероятности символов и жадное прочтение (текст и оценка — как у RapidOCR)."""
    return Lattice(*rec_probs(crop))


def recognize(crop: np.ndarray) -> tuple[str, float]:
    lat = read_lattice(crop)
    return lat.text, lat.score


def _box_sides(boxes: np.ndarray):
    w = np.linalg.norm(boxes[:, 1] - boxes[:, 0], axis=1)
    h = np.linalg.norm(boxes[:, 3] - boxes[:, 0], axis=1)
    return w, h


def _crop(img: np.ndarray, box: np.ndarray, pad: int = 4) -> np.ndarray:
    x0, y0 = np.floor(box.min(0)).astype(int) - pad
    x1, y1 = np.ceil(box.max(0)).astype(int) + pad
    H, W = img.shape[:2]
    return img[max(y0, 0):min(y1, H), max(x0, 0):min(x1, W)]


def orientation(img: np.ndarray) -> int:
    """Число поворотов np.rot90 (против часовой), после которых текст читается слева направо.

    Детектор даёт рамки строк: если их больше «стоячих», лист повёрнут на 90/270, иначе 0/180.
    Из двух вариантов выбираем тот, где распознаватель увереннее на самых крупных строках.
    """
    boxes = detect(img)
    if len(boxes) == 0:
        return 0
    w, h = _box_sides(boxes)
    candidates = (1, 3) if (h > 1.5 * w).sum() > (w > 1.5 * h).sum() else (0, 2)
    order = np.argsort(-(w * h))[:ORIENT_SAMPLES]
    crops = [_crop(img, boxes[i]) for i in order]
    best, best_score = candidates[0], -1.0
    for k in candidates:
        scores = [recognize(np.rot90(c, k))[1] for c in crops if c.size]
        s = float(np.mean(scores)) if scores else 0.0
        if s > best_score:
            best, best_score = k, s
    return best


def line_mask(img: np.ndarray) -> np.ndarray:
    """Длинные горизонтали (графы, рамка) на уменьшенном листе; текст отсекается.
    Вертикальное расширение перед «открытием» — чтобы наклонённая линия не рвалась на ступеньки."""
    small = cv2.resize(img, None, fx=SKEW_SCALE, fy=SKEW_SCALE, interpolation=cv2.INTER_AREA)
    bw = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 15, 10)
    W = small.shape[1]
    dil = cv2.dilate(bw, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 5)))
    lines = cv2.morphologyEx(dil, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (W // 30, 1)))
    return cv2.bitwise_and(lines, bw)


def projection_sharpness(mask: np.ndarray, deg: float) -> float:
    """Насколько резко линии ложатся в ряды при повороте на deg: сумма квадратов проекции."""
    h, w = mask.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1.0)
    rot = cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    proj = rot.sum(axis=1, dtype=np.float64)
    return float((proj * proj).sum())


def skew_from_rules(img: np.ndarray) -> float | None:
    """Наклон по длинным линиям: угол, при котором проекция маски линий самая резкая.
    Сначала грубый перебор (шаг 0,25°), затем точный (шаг 0,02°) вокруг лучшего."""
    mask = line_mask(img)
    if cv2.countNonZero(mask) < mask.shape[1]:  # линий почти нет
        return None
    coarse = np.arange(-MAX_SKEW_DEG, MAX_SKEW_DEG + 1e-9, 0.25)
    best = max(coarse, key=lambda d: projection_sharpness(mask, d))
    fine = np.arange(best - 0.25, best + 0.25 + 1e-9, 0.02)
    best = max(fine, key=lambda d: projection_sharpness(mask, d))
    # поворот на best выпрямляет лист; наклон — с обратным знаком (как у rotate)
    return float(round(best, 3))


def skew_angle(img: np.ndarray, boxes: np.ndarray | None = None) -> float:
    """Наклон листа в градусах: по линиям таблиц, а без них — по рамкам строк текста."""
    by_rules = skew_from_rules(img)
    if by_rules is not None:
        return by_rules
    boxes = detect(img) if boxes is None else boxes
    if len(boxes) == 0:
        return 0.0
    v = boxes[:, 1] - boxes[:, 0]
    w = np.linalg.norm(v, axis=1)
    ok = w > 3 * np.linalg.norm(boxes[:, 3] - boxes[:, 0], axis=1)
    if ok.sum() < 3:
        return 0.0
    ang = np.degrees(np.arctan2(v[ok, 1], v[ok, 0]))
    ang, w = ang[np.abs(ang) < MAX_SKEW_DEG], w[ok][np.abs(ang) < MAX_SKEW_DEG]
    if len(ang) == 0:
        return 0.0
    idx = np.argsort(ang)
    cum = np.cumsum(w[idx])
    return float(ang[idx][np.searchsorted(cum, cum[-1] / 2)])


def rotate(img: np.ndarray, deg: float) -> np.ndarray:
    H, W = img.shape[:2]
    m = cv2.getRotationMatrix2D((W / 2, H / 2), deg, 1.0)
    return cv2.warpAffine(img, m, (W, H), flags=cv2.INTER_LINEAR, borderValue=255)


def ocr_lines(img: np.ndarray) -> list[Line]:
    r = rapid(img, det=True, cls=True, rec=True)
    if r.boxes is None:
        return []
    return [Line(np.asarray(b, dtype=np.float32), t, float(s)) for b, t, s in zip(r.boxes, r.txts, r.scores)]


def normalize_contrast(img: np.ndarray) -> np.ndarray:
    """Растягиваем яркость: самое тёмное → чёрный, бумага → белый (бледные и серые сканы)."""
    lo, hi = np.percentile(img, (0.5, 60))  # бумага занимает большую часть листа
    if hi - lo < 1:
        return img
    x = (img.astype(np.float32) - lo) * (255.0 / (hi - lo))
    return np.clip(x, 0, 255).astype(np.uint8)


def prepare(number: int, raw: np.ndarray, watch=None) -> Page:
    """watch(событие) — для интерфейса: лист выпрямлен (строки текста ещё не прочитаны)."""
    raw = normalize_contrast(raw)
    k = orientation(raw)
    img = np.ascontiguousarray(np.rot90(raw, k))
    angle = skew_angle(img)
    if abs(angle) > 0.05:
        img = rotate(img, angle)
    if watch:
        watch({"t": "upright", "page": number, "quarter": int(k), "angle": round(float(angle), 2), "image": img})
    return Page(number=number, image=img, lines=ocr_lines(img))
