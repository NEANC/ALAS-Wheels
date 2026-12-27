# ALAS Wheels

为 [AzurLaneAutoScript](https://github.com/LmeSzinc/AzurLaneAutoScript) 提供 CPython 3.12 的 CPU 推理环境，使用 uv 安装。OpenCV 和 MXNet 在每种目标系统上从源码编译。仓库不包含游戏客户端或用户数据。

## 选择安装包

在 [CPython 3.12 发布页](https://github.com/NEANC/ALAS-Wheels/releases/tag/cp312-alas2) 下载同一平台的 `opencv_python_headless` 和 `mxnet`，再下载共用的 `cnocr-1.2.3.1+alas2-py3-none-any.whl` 和 [runtime.in](runtime.in)。校验文件为 `SHA256SUMS`。

| 系统与架构 | 两个原生 wheel 的文件名结尾 |
| --- | --- |
| Linux x86-64 | `cp312-cp312-linux_x86_64.whl` |
| Linux ARM64 | `cp312-cp312-linux_aarch64.whl` |
| macOS 14 或更高版本，Apple Silicon | `cp312-cp312-macosx_14_0_arm64.whl` |
| Windows x86-64 | `cp312-cp312-win_amd64.whl` |

Linux 在 Ubuntu 22.04 原生构建，建议使用 Ubuntu 22.04 或 Debian 12 及以上版本的 glibc 系统。未提供 musllinux 或 Windows ARM64 包。3.8 用户可以继续使用 [Linux x86-64 历史版](https://github.com/NEANC/ALAS-Wheels/releases/tag/cp38-alas2)，历史版依赖和构建脚本保留在对应标签。

## 安装

把三个 wheel 和 `runtime.in` 放在 ALAS 源码根目录下的 `wheels` 文件夹。在 ALAS 根目录执行以下命令。使用新的虚拟环境，保留原环境以便回退。

```bash
uv venv --python 3.12 .venv-alas312
uv pip install --python .venv-alas312 --find-links ./wheels -r wheels/runtime.in cnocr==1.2.3.1+alas2
uv pip check --python .venv-alas312
```

Linux 和 macOS 运行 `.venv-alas312/bin/python gui.py`，Windows 运行 `.\.venv-alas312\Scripts\python.exe gui.py`。如果使用 ALAS 部署工具，请将其解释器指向这个环境，并关闭 `InstallDependencies`，避免上游安装器重新安装旧版本。设备连接还需要可用的 ADB。

## 包的内容和限制

- OpenCV 4.11.0.86 保留 core、imgproc、imgcodecs、photo 和 highgui，x86-64 启用 Intel IPP。仅验证 ALAS 无界面识别用法。视频解码由 PyAV 完成。
- Apache MXNet 1.9.1 使用 OpenBLAS 和静态 OpenCV，保留图像操作和动态算子注册。Python 适配只修改包内已失效的 NumPy 布尔类型名和 distutils 版本比较。未启用 CUDA 或 oneDNN。
- CnOCR 1.2.3.1 保留上游 Python 代码和许可证，重新声明适用于 ALAS 推理的依赖，使 uv 可以直接解析本仓库的 MXNet 和 OpenCV。未覆盖训练和其他模型。没有默认安装 GluonCV、Matplotlib 和绘图库依赖。
- 保留地图与岛屿算法所需的 SciPy、scrcpy 使用的 PyAV、GIF 模板使用的 imageio、Bark 使用的 PyCryptodome 和 minitouch 使用的 websockets。旧版 adbutils 直接导入 pkg_resources，配合 uiautomator2 的 packaging 约束使用 setuptools 70.3.0。

## 构建与复测

[源码清单](sources.json) 固定输入及 SHA-256，包括 Apache MXNet、OpenBLAS、OpenCV、[swordfeng 的跨平台补丁](https://github.com/swordfeng/mxnet-build/tree/rev1) 和 [ALAS 测试版本](https://github.com/LmeSzinc/AzurLaneAutoScript/tree/c2905a574e1be21d385e7d92aed2fc98d7dbb3b2)。各组件的许可和第三方声明随 wheel 分发。

1. 运行 [原生编译](.github/workflows/native.yml)，选择所需平台。产物 `native-平台名` 包含 OpenCV 扩展和 MXNet 动态库。
2. 在 [安装和验证](.github/workflows/package.yml) 中选择相同平台并填写原生编译的运行 ID。该工作流使用 CPython 3.12，执行打包单元测试、uv 安装与依赖检查、真实模型测试、素材回放和上游用例。
3. [发布工作流](.github/workflows/release.yml) 接受四个成功的验证运行 ID，核对共用 CnOCR 文件，汇总四个平台的 wheel，创建附带校验清单的草稿。

[smoke.py](smoke.py) 检查 ALAS 主模块直接引用的 86 个 OpenCV 接口和五套 OCR 模型的单行、批量识别。[replay.py](replay.py) 比较 4,861 张 PNG、148 个通用 OCR 区域、3 个专用计数区域和 974 个 GIF 模板共 8,762 帧。公开仓库缺少部分 `collection/` 截图，[check_alas.py](check_alas.py) 保留失败与跳过记录，并对异常类型、通过数和总数进行检查。没有使用游戏账号实测。

## NPU

[ALAS 的设备选择](https://github.com/LmeSzinc/AzurLaneAutoScript/blob/c2905a574e1be21d385e7d92aed2fc98d7dbb3b2/module/ocr/al_ocr.py) 和 [MXNet 1.9.1 上下文](https://mxnet.apache.org/versions/1.9.1/api/python/docs/api/mxnet/context/index.html) 没有 NPU 执行选项。五套模型都包含 GRU 循环网络。若迁移到 [OpenVINO NPU](https://docs.openvino.ai/2026/openvino-workflow/running-inference/inference-devices-and-modes/npu-device.html) 或 [Core ML](https://apple.github.io/coremltools/docs-guides/source/load-and-convert-model.html)，需要另行适配模型和推理路径，并在目标设备上核实算子分配及识别结果。当前安装包使用 CPU。
