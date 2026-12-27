"""在挂载了 ALAS 仓库的 Linux 镜像内验证核心运行依赖。"""
import ssl
import sys
from importlib.metadata import version

import av
import cv2
import numpy as np

from module.ocr.models import OCR_MODEL

assert sys.version_info[:2] == (3, 12)
assert sys.prefix == "/opt/venv"
assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
assert cv2.__version__ == "4.11.0"
assert version("mxnet") == "1.9.1+alas2"
assert version("cnocr") == "1.2.3.1+alas2"
assert version("opencv-python-headless") == "4.11.0.86+alas2"
av.CodecContext.create("h264", "r")

# 模拟 ALAS 提交给数字模型的白底窄字图像。
image = np.full((32, 68), 255, dtype=np.uint8)
cv2.putText(image, "123", (2, 26), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2, cv2.LINE_AA)
image = cv2.resize(image, (40, 32))
ok, png = cv2.imencode(".png", image)
assert ok and np.array_equal(cv2.imdecode(png, cv2.IMREAD_GRAYSCALE), image)
result = "".join(OCR_MODEL.azur_lane.ocr_for_single_line(image))
assert result == "123", result
print("OCR", result)
