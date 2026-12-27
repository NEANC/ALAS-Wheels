"""使用上游 OpenCV 源码构建 ALAS 使用的五个模块。"""
import os
import platform
import subprocess
import sys
import sysconfig
import tarfile
from pathlib import Path


def target():
    """依据解释器和本机架构选择 wheel 标签。"""
    if sys.platform == "win32":
        return sysconfig.get_platform().replace("-", "_")
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "macosx_14_0_arm64"
    if sys.platform == "linux":
        return "linux_" + platform.machine()
    raise SystemExit("Unsupported platform")


def compile_cv(system):
    """只编译 Python 绑定及依赖，在 x86-64 上启用 IPP 和 AVX2 运行时分派。"""
    import numpy
    from build import CACHE, SOURCES, fetch

    source = fetch(CACHE, SOURCES["src"])
    root = CACHE.resolve()
    src = root / "opencv-python-headless-4.7.0.72" / "opencv"
    if not src.is_dir():
        with tarfile.open(source) as t:
            t.extractall(root, filter="data")
    dest = root / ("build-" + system)
    windows = system.startswith("win")
    if windows:
        generator = ["-G", "Visual Studio 17 2022", "-A", "x64"]
        lib = Path(sys.base_prefix) / "libs" / "python38.lib"
    else:
        generator = ["-G", "Ninja"]
        lib = Path(sysconfig.get_config_var("LIBDIR")) / sysconfig.get_config_var("LDLIBRARY")
    args = [
        "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_LIST=core,imgproc,imgcodecs,photo,python3",
        "-DBUILD_SHARED_LIBS=OFF", "-DBUILD_opencv_python3=ON", "-DBUILD_opencv_python2=OFF",
        "-DOPENCV_SKIP_PYTHON_LOADER=ON", "-DPYTHON3_EXECUTABLE=" + sys.executable,
        "-DPYTHON3_INCLUDE_DIR=" + sysconfig.get_path("include"), "-DPYTHON3_LIBRARY=" + str(lib),
        "-DPYTHON3_NUMPY_INCLUDE_DIRS=" + numpy.get_include(),
        "-DBUILD_TESTS=OFF", "-DBUILD_PERF_TESTS=OFF", "-DBUILD_EXAMPLES=OFF",
        "-DBUILD_opencv_apps=OFF", "-DBUILD_WITH_STATIC_CRT=OFF",
    ]
    for name in "ITT LAPACK OPENCL FFMPEG GSTREAMER GTK QT V4L OPENEXR JASPER OPENJPEG".split():
        args.append("-DWITH_" + name + "=OFF")
    for name in ("JPEG", "PNG", "WEBP", "TIFF"):
        args.extend(["-DWITH_" + name + "=ON", "-DBUILD_" + name + "=ON"])
    if system in ("linux_x86_64", "win_amd64"):
        ipp = fetch(CACHE, SOURCES["ippwin" if windows else "ipp"])
        args.extend(["-DWITH_IPP=ON", "-DOPENCV_IPPICV_URL=" + ipp.parent.resolve().as_uri() + "/",
                     "-DCPU_BASELINE=SSE3", "-DCPU_DISPATCH=SSE4_1,AVX2"])
    else:
        args.append("-DWITH_IPP=OFF")
    if system.startswith("linux"):
        args.extend(["-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG -ffunction-sections -fdata-sections",
                     "-DCMAKE_MODULE_LINKER_FLAGS=-Wl,--gc-sections"])
    if system.startswith("macosx"):
        args.extend(["-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0", "-DCMAKE_OSX_ARCHITECTURES=arm64",
                     "-DBUILD_ZLIB=OFF"])
    subprocess.run(["cmake", "-S", str(src), "-B", str(dest), *generator, *args], check=True)
    subprocess.run(["cmake", "--build", str(dest), "--config", "Release", "--target", "opencv_python3",
                    "--parallel", str(min(4, os.cpu_count() or 1))], check=True)
    module, = dest.rglob("cv2*.pyd" if windows else "cv2*.so")
    if system.startswith("linux"):
        subprocess.run(["strip", "--strip-unneeded", str(module)], check=True)
    return module
