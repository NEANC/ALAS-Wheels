from pathlib import Path
from module.device.method.adb import Adb
from module.dorm.dorm import OCR_FILL
from module.raid.raid import raid_ocr
from module.ocr.ocr import Ocr
from importlib.metadata import version
from PIL import Image

print("OpenCV", version("opencv-python-headless"))
for path, model in [
    ("dorm/OCR_DORM_FILL.png", OCR_FILL),
    ("raid/GORIZIA_OCR_REMAIN_HARD.png", raid_ocr("raid_20230629", "hard")),
    ("raid/HUANCHANG_OCR_REMAIN_EX.png", raid_ocr("raid_20240130", "ex")),
]:
    frame = Adb._Adb__load_screenshot(Path("assets/cn", path).read_bytes(), 0)
    basic = Ocr(Image.fromarray(frame).getbbox())
    print("OCR comparison", path, repr(basic.ocr(frame)), model.ocr(frame))
