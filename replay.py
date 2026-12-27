"""在指定的 ALAS 源码中重放素材，核对 CPython 3.8 +alas2 的基准结果。"""
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

BASELINE = {
    "images": "7eea946ae3256ec4518a06069b3d90ea9c994a0df471ba148f7bace5516f07ce",
    "digits": "d096aed35c6d2ce3d375d489803c54e8e1c003def8a6e9c51712baf397adde32",
    "gif": "186b04d3c41690f1ca2d04a925dad8ce20846004ef5ae1959d9afc1a369af12d",
}


def compare(name, results):
    """比较路径、每张图的输出、每段动画的帧数和匹配结果。"""
    digest = hashlib.sha256(json.dumps(results, sort_keys=True).encode()).hexdigest()
    print(name, len(results), digest, flush=True)
    if digest != BASELINE[name] and name == "digits":
        print("OCR results", json.dumps(results, sort_keys=True), flush=True)
    return digest == BASELINE[name]


def main():
    """从锁定的 ALAS 仓库根目录运行，结果按 POSIX 路径排序。"""
    sys.path.insert(0, str(Path.cwd()))
    from module.base.template import Template
    from module.device.method.adb import Adb
    from module.ocr.ocr import Ocr

    from module.dorm.dorm import OCR_FILL
    from module.raid.raid import raid_ocr

    # 这三个区域需要游戏对应的颜色过滤、图标裁剪和数字白名单。
    counters = {
        "assets/cn/dorm/OCR_DORM_FILL.png": (OCR_FILL, (0, 40000, 40000)),
        "assets/cn/raid/GORIZIA_OCR_REMAIN_HARD.png": (raid_ocr("raid_20230629", "hard"), (15, 0, 15)),
        "assets/cn/raid/HUANCHANG_OCR_REMAIN_EX.png": (raid_ocr("raid_20240130", "ex"), 0),
    }
    images, digits, gifs = {}, {}, {}
    for path in sorted(Path("assets").rglob("*.png")):
        frame = Adb._Adb__load_screenshot(path.read_bytes(), 0)
        images[path.as_posix()] = hashlib.sha256(frame.tobytes()).hexdigest()
        if path.as_posix() in counters:
            counter, expected = counters[path.as_posix()]
            result = counter.ocr(frame)
            print("counter", path.name, result)
            if result != expected:
                raise ValueError((path, result, expected))
        elif "ocr_" in path.name.lower() or "_ocr" in path.name.lower():
            box = Image.fromarray(frame).getbbox()
            if box:
                model = Ocr(box, lang="azur_lane_jp" if path.parts[1] == "jp" else "azur_lane")
                model.SHOW_LOG = False
                digits[path.as_posix()] = model.ocr(frame)
    checks = {"images": compare("images", images), "digits": compare("digits", digits)}
    for path in sorted(Path("assets").rglob("*.gif")):
        template = Template(path.as_posix())
        frames = template.image
        digest = hashlib.sha256()
        for frame in frames:
            digest.update(frame.tobytes())
        gifs[path.as_posix()] = [len(frames), digest.hexdigest(), bool(template.match(frames[0]))]
        template._image = None
    checks["gif"] = compare("gif", gifs)
    print("frames", sum(item[0] for item in gifs.values()))
    if not all(checks.values()):
        raise ValueError("ALAS 3.8 baseline mismatch: " + str(checks))


if __name__ == "__main__":
    main()
