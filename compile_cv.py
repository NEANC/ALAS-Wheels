"""在当前架构上用 OpenBLAS、OpenCV 和 Apache MXNet 源码构建 CPU 库。"""
import os
import platform
import subprocess
import sys
import sysconfig
import tarfile
from pathlib import Path

from build import CACHE, SOURCES, fetch

ROOT = CACHE.resolve()
PREFIX = ROOT / "prefix"
JOBS = str(min(4, os.cpu_count() or 1))


def python_abi(version=sys.version_info[:2]):
    """仅允许生成 CPython 3.8 和 3.12 的 ABI 标签。"""
    if sys.implementation.name != "cpython" or version not in ((3, 8), (3, 12)):
        raise ValueError("CPython 3.8 or 3.12 required")
    return "cp3" + str(version[1])


def target():
    """根据当前解释器选择平台标签。"""
    if sys.platform == "win32":
        return sysconfig.get_platform().replace("-", "_")
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "macosx_14_0_arm64"
    if sys.platform == "linux":
        return "linux_" + platform.machine()
    raise SystemExit("Unsupported platform")


def unpack(key):
    """核对并解开锁定的源码归档，避免覆盖已经配置的源码。"""
    archive = fetch(ROOT, SOURCES[key])
    with tarfile.open(archive) as tar:
        source = ROOT / tar.getmembers()[0].name.split("/")[0]
        if not (source / ".extracted").exists():
            members = tar.getmembers()
            if key == "mxnet" and sys.platform == "win32":
                # oneDNN 已关闭，Windows 上这些失效链接会被 CMake 作为头文件收集。
                members = [m for m in members if "/include/mkldnn/" not in m.name or not m.issym()]
            tar.extractall(ROOT, members=members, filter="data")
            (source / ".extracted").touch()
    return source


def cmake(source, folder, flags, targets):
    """把编译、安装目录隔离在本仓库缓存内。"""
    base = ["cmake", "-G", "Ninja", "-S", str(source), "-B", str(folder),
            "-DCMAKE_POSITION_INDEPENDENT_CODE=ON", "-DCMAKE_INSTALL_PREFIX=" + PREFIX.as_posix(),
            "-DCMAKE_PREFIX_PATH=" + PREFIX.as_posix()]
    if sys.platform == "darwin":
        base += ["-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0", "-DCMAKE_OSX_ARCHITECTURES=arm64"]
    subprocess.run([*base, *flags], check=True)
    subprocess.run(["cmake", "--build", str(folder), "--parallel", JOBS, "--target", *targets], check=True)


def compile_blas(system):
    """用 OpenBLAS 的 C 版 LAPACK 避免分发独立 Fortran 运行库。"""
    source = unpack("openblas")
    flags = ["-DCMAKE_BUILD_TYPE=Release", "-DBUILD_STATIC_LIBS=ON", "-DBUILD_SHARED_LIBS=OFF",
             "-DNOFORTRAN=1", "-DBUILD_TESTING=OFF", "-DDYNAMIC_ARCH=ON"]
    if system in ("linux_x86_64", "win_amd64"):
        # 公共代码使用保守基线，仍按实际 CPU 分派 SSE、AVX 和 AVX2 内核。
        flags.extend(["-DTARGET=CORE2", "-DNO_AVX512=1"])
    if system == "win_amd64":
        flags.extend(["-DCMAKE_C_FLAGS=/W0", "-DCMAKE_C_COMPILER=clang-cl", "-DCMAKE_CXX_COMPILER=clang-cl",
                      "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL"])
    cmake(source, ROOT / "blas-build", flags, ["install"])


def compile_cv(system):
    """同时生成 Python 模块和供 MXNet 静态链接的图像读取模块。"""
    import numpy

    source = unpack("src") / "opencv"
    dest = ROOT / "cv-build"
    if sys.platform == "win32":
        lib = Path(sys.base_prefix) / "libs" / ("python" + python_abi()[2:] + ".lib")
    else:
        lib = Path(sysconfig.get_config_var("LIBDIR")) / sysconfig.get_config_var("LDLIBRARY")
    flags = [
        "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_LIST=core,imgproc,imgcodecs,photo,highgui,python3",
        "-DBUILD_SHARED_LIBS=OFF", "-DBUILD_opencv_python3=ON", "-DBUILD_opencv_python2=OFF",
        "-DOPENCV_SKIP_PYTHON_LOADER=ON", "-DPYTHON3_EXECUTABLE=" + Path(sys.executable).as_posix(),
        "-DPYTHON3_INCLUDE_DIR=" + Path(sysconfig.get_path("include")).as_posix(),
        "-DPYTHON3_LIBRARY=" + lib.as_posix(),
        "-DPYTHON3_NUMPY_INCLUDE_DIRS=" + Path(numpy.get_include()).as_posix(),
        "-DBUILD_TESTS=OFF", "-DBUILD_PERF_TESTS=OFF", "-DBUILD_EXAMPLES=OFF",
        "-DBUILD_opencv_apps=OFF", "-DBUILD_WITH_STATIC_CRT=OFF", "-DWITH_ADE=OFF",
    ]
    for name in "ITT LAPACK OPENCL FFMPEG GSTREAMER GTK QT V4L OPENEXR JASPER OPENJPEG MSMF".split():
        flags.append("-DWITH_" + name + "=OFF")
    for name in ("JPEG", "PNG", "WEBP", "TIFF"):
        flags.extend(["-DWITH_" + name + "=ON", "-DBUILD_" + name + "=ON"])
    if system in ("linux_x86_64", "win_amd64"):
        ipp = fetch(ROOT, SOURCES["ippwin" if sys.platform == "win32" else "ipp"])
        flags.extend(["-DWITH_IPP=ON", "-DOPENCV_IPPICV_URL=" + ipp.parent.as_uri() + "/",
                      "-DCPU_BASELINE=SSE3", "-DCPU_DISPATCH=SSE4_1,AVX2"])
    else:
        flags.append("-DWITH_IPP=OFF")
    if sys.platform == "darwin":
        flags.append("-DBUILD_ZLIB=OFF")
    cmake(source, dest, flags, ["opencv_python3", "opencv_highgui"])
    module, = dest.rglob("cv2*.pyd" if sys.platform == "win32" else "cv2*.so")
    return module


def prepare_mxnet():
    """使用锁定的跨平台 C++ 补丁，Python 兼容修改由打包阶段单独处理。"""
    source = unpack("mxnet")
    patch = fetch(ROOT, SOURCES["mxpatch"])
    stamp = source / ".patched"
    if not stamp.exists():
        subprocess.run(["git", "apply", "--exclude=python/*", str(patch)], cwd=source,
                       env={**os.environ, "GIT_CEILING_DIRECTORIES": str(ROOT)}, check=True)
        if "CMAKE_SYSTEM_PROCESSOR STREQUAL x86_64" not in (source / "CMakeLists.txt").read_text():
            raise RuntimeError("MXNet source patch did not apply")
        stamp.touch()
    return source


def compile_mxnet():
    """从源码构建带 OpenCV 的 MXNet 原生 CPU 后端。"""
    source = prepare_mxnet()
    dest = ROOT / "mx-build"
    config = "Release" if sys.platform == "win32" else "Distribution"
    flags = [
        "-DCMAKE_BUILD_TYPE=" + config, "-DCMAKE_INSTALL_INCLUDEDIR=" + (PREFIX / "include").as_posix(),
        "-DUSE_BLAS=open", "-DUSE_CUDA=OFF", "-DUSE_OPENMP=OFF", "-DOpenCV_STATIC=ON",
        "-DOpenCV_DIR=" + (ROOT / "cv-build").as_posix(), "-DUSE_OPENCV=ON",
        "-DUSE_MKL_IF_AVAILABLE=OFF", "-DUSE_MKLDNN=OFF", "-DUSE_F16C=OFF",
        "-DUSE_JEMALLOC=OFF", "-DUSE_OPERATOR_TUNING=OFF", "-DBUILD_TESTING=OFF",
    ]
    if sys.platform == "win32":
        flags.extend(["-DMXNET_FORCE_SHARED_CRT=ON", "-DCMAKE_POLICY_DEFAULT_CMP0091=NEW",
                      "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL"])
    if sys.platform == "linux":
        flags.append("-DCMAKE_CXX_FLAGS=-include cstdint -include limits -include array -include string")
    cmake(source, dest, flags, ["mxnet"])
    name = {"win32": "libmxnet.dll", "darwin": "libmxnet.dylib", "linux": "libmxnet.so"}[sys.platform]
    return next(dest.rglob(name))


def main():
    """保存当前解释器的 OpenCV，3.12 任务同时构建共用的 MXNet。"""
    system = target()
    abi = python_abi()
    modules = [compile_cv(system)]
    # MXNet 通过 ctypes 加载同平台的 C 接口，只需编译一次。
    if abi == "cp312":
        compile_blas(system)
        modules.append(compile_mxnet())
    out = Path("native")
    out.mkdir(exist_ok=True)
    for module in modules:
        if sys.platform == "linux":
            subprocess.run(["strip", "--strip-unneeded", str(module)], check=True)
        (out / module.name).write_bytes(module.read_bytes())


if __name__ == "__main__":
    main()
