"""通过 ALAS 本地服务分别调用五套识别模型并核对结果。"""
import os
from pathlib import Path
import numpy as np
from PIL import Image
from module.ocr.rpc import ModelProxy

ModelProxy.init("127.0.0.1:22269")
assert ModelProxy.online
try:
    for name, text in {"azur_lane": "123", "azur_lane_jp": "123", "cnocr": "石油", "jp": "委託", "tw": "出擊"}.items():
        image = np.array(Image.open(Path(os.environ["GITHUB_WORKSPACE"]) / "samples" / (name + ".png")))
        proxy = ModelProxy(name)
        assert "".join(proxy.atomic_ocr_for_single_line(image)) == text
        assert ["".join(w) for w in proxy.atomic_ocr_for_single_lines([image, image])] == [text, text]
        assert proxy.online
        print("RPC OK", name)
    assert ModelProxy.client.hello() == "hello"
finally:
    ModelProxy.close()
