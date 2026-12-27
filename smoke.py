"""对已安装的两个 wheel 运行 ALAS 图像接口和真实模型测试。"""
import ast
import json
import os
import sys
import tarfile
from importlib.metadata import version
from pathlib import Path
from PIL import Image

SAMPLES = Path(__file__).resolve().parent / 'samples'

import cv2
import numpy as np

from build import CACHE, SOURCES, fetch


def extract_alas():
    """使用同一提交的代码和模型，始终核验归档。"""
    archive = fetch(CACHE, SOURCES["alas"])
    with tarfile.open(archive) as files:
        files.extractall(CACHE, filter="data")
    return (CACHE / ("AzurLaneAutoScript-" + archive.name)).resolve()


def verify(alaroot):
    """用 ALAS 引用的 cv2 接口和五个模型检查安装结果。"""
    sys.path.insert(0, str(alaroot))
    os.chdir(alaroot)
    from module.ocr.models import OCR_MODEL

    names = set()
    for path in Path("module").rglob("*.py"):
        code = path.read_text("utf-8-sig")
        if "cv2." in code:
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "cv2":
                    names.add(node.attr)
    missing = sorted(n for n in names if not hasattr(cv2, n))
    assert len(names) > 70 and not missing, missing
    print("OpenCV API count", len(names))
    image = np.full((32, 68), 255, dtype=np.uint8)
    cv2.putText(image, "123", (2, 26), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2, cv2.LINE_AA)
    image = cv2.resize(image, (40, 32))
    ok, png = cv2.imencode(".png", image)
    assert ok and np.array_equal(cv2.imdecode(png, cv2.IMREAD_GRAYSCALE), image)
    assert cv2.fastNlMeansDenoising(image).shape == image.shape
    assert cv2.matchTemplate(image, image, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.99
    import mxnet as mx

    assert "bool" not in vars(np)
    assert mx.__version__ == "1.9.1"
    sample = SAMPLES / "azur_lane.png"
    decoded = mx.image.imdecode(sample.read_bytes())
    assert np.array_equal(decoded.asnumpy(), mx.image.imread(str(sample)).asnumpy())
    assert mx.image.imresize(decoded, 35, 32).shape == (32, 35, 3)
    results = {}
    expected = {"azur_lane": "123", "azur_lane_jp": "123", "cnocr": "石油", "jp": "委託", "tw": "出擊"}
    for name, word in expected.items():
        image = np.array(Image.open(SAMPLES / (name + ".png")))
        model = getattr(OCR_MODEL, name)
        text = "".join(model.atomic_ocr_for_single_line(image))
        batch = model.atomic_ocr_for_single_lines([image, image])
        results[name] = [text, ["".join(line) for line in batch]]
        assert results[name] == [word, [word, word]], (name, results[name])
    print(json.dumps(results))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    assert sys.version_info[:2] in ((3, 8), (3, 12))
    assert cv2.__version__ == "4.11.0"
    for package in ("mxnet", "opencv-python-headless", "cnocr"):
        print(package, version(package))
        assert version(package).endswith("+alas2")
    verify(extract_alas())
