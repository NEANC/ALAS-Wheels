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


def verify_runtime():
    """覆盖 scrcpy 解码、地图信号、岛屿规划、截图解压和安卓离线安装资源。"""
    import av
    import lz4.block
    import uiautomator2cache
    from Crypto.Cipher import AES
    from lxml import etree
    from scipy import optimize, signal

    # 用 FFmpeg 合成的 32×16 黑色 H.264 关键帧，按 scrcpy 的分片输入方式解码。
    frame = bytes.fromhex("000000016742c00ada2ec0440000030004000003000a3c489a80"
                          "0000000168ce0fc80000016588843a2628000902c9e0")
    codec = av.CodecContext.create("h264", "r")
    packets = codec.parse(frame[:20]) + codec.parse(frame[20:]) + codec.parse()
    decoded = [image for packet in packets for image in codec.decode(packet)] + codec.decode(None)
    image, = decoded
    rgb = image.to_ndarray(format="rgb24")
    assert rgb.shape == (16, 32, 3) and not rgb.any()
    assert lz4.block.decompress(lz4.block.compress(rgb.tobytes())) == rgb.tobytes()
    assert signal.find_peaks([0, 1, 0, 3, 0])[0].tolist() == [1, 3]
    result = optimize.milp(c=[-1], integrality=1, bounds=optimize.Bounds(0, 1.5))
    assert result.success and np.allclose(result.x, [1])
    assert AES.block_size == 16
    assert etree.fromstring(b'<node text="ok"/>').xpath("@text") == ["ok"]
    cache = Path(uiautomator2cache.__file__).parent / "cache"
    names = {p.name for p in cache.glob("*/*") if p.is_file() and p.stat().st_size}
    assert {"app-uiautomator.apk", "app-uiautomator-test.apk", "minicap", "minicap.so", "minitouch",
            "atx-agent_0.10.0_linux_386.tar.gz", "atx-agent_0.10.0_linux_armv7.tar.gz"} <= names
    print("H.264, LZ4, SciPy, AES, XML and Android resources OK")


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
    if sys.version_info[:2] == (3, 12):
        verify_runtime()
    verify(extract_alas())
