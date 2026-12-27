"""在同一运行器对照两个 CPython 版本的截图解码、模板匹配和模型识别耗时。"""
import json
import os
import sys
import time
from pathlib import Path
from statistics import median

import cv2
import numpy as np
from PIL import Image
from module.ocr.models import OCR_MODEL


def measure(fn, count):
    """预热后取七组平均耗时的中位数，单位为毫秒。"""
    fn()
    durations = []
    for _ in range(7):
        start = time.perf_counter()
        for _ in range(count):
            fn()
        durations.append((time.perf_counter() - start) * 1000 / count)
    return round(median(durations), 3)


cv2.setNumThreads(2)
view = np.random.default_rng(888).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
crop = view[195:231, 340:406].copy()
small = view[180:300, 300:580].copy()
png = np.frombuffer(Path("assets/cn/campaign/OCR_COIN.png").read_bytes(), dtype=np.uint8)
digits = np.array(Image.open(Path(os.environ["GITHUB_WORKSPACE"]) / "samples/azur_lane.png"))
model = OCR_MODEL.azur_lane
assert "".join(model.atomic_ocr_for_single_line(digits)) == "123"
assert ["".join(x) for x in model.atomic_ocr_for_single_lines([digits] * 8)] == ["123"] * 8
assert cv2.minMaxLoc(cv2.matchTemplate(view, crop, cv2.TM_CCOEFF_NORMED))[3] == (340, 195)
print("timings", sys.version.split()[0], json.dumps({
    "png": measure(lambda: cv2.imdecode(png, cv2.IMREAD_COLOR), 4),
    "small": measure(lambda: cv2.matchTemplate(small, crop, cv2.TM_CCOEFF_NORMED), 15),
    "full": measure(lambda: cv2.matchTemplate(view, crop, cv2.TM_CCOEFF_NORMED), 2),
    "ocr": measure(lambda: model.atomic_ocr_for_single_line(digits), 8),
    "batch": measure(lambda: model.atomic_ocr_for_single_lines([digits] * 8), 3),
}))
