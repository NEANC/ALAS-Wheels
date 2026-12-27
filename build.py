"""为 ALAS 打包经过校验的 OpenCV 扩展和 MXNet CPU 运行库。"""
import base64
import csv
import hashlib
import io
import json
import re
import sys
import tarfile
import time
import zipfile
from urllib.error import HTTPError
from pathlib import Path
from urllib.request import urlopen

SOURCES = json.loads(Path(__file__).with_name("sources.json").read_text("utf8"))
CACHE = Path(".cache")
DIST = Path("dist")


def python_abi(version=sys.version_info[:2]):
    """仅允许生成 CPython 3.8 和 3.12 的 ABI 标签。"""
    if sys.implementation.name != "cpython" or version not in ((3, 8), (3, 12)):
        raise ValueError("CPython 3.8 or 3.12 required")
    return "cp3" + str(version[1])


NUMPY = "numpy==1.23.5" if sys.version_info[:2] == (3, 8) else "numpy==1.26.4"


def fetch(folder, spec):
    """先核对锁定的 SHA-256，再使用已有缓存或写入新文件。"""
    path = folder / spec["url"].split("/")[-1]
    if path.is_file():
        data = path.read_bytes()
    else:
        for attempt in range(4):
            try:
                with urlopen(spec["url"], timeout=180) as response:
                    data = response.read()
                break
            except HTTPError as exc:
                if attempt == 3 or (exc.code != 429 and exc.code < 500):
                    raise
                time.sleep(3 * 2 ** attempt)
    if hashlib.sha256(data).hexdigest() != spec["sha256"]:
        raise ValueError("SHA-256 mismatch: " + path.name)
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def check_arch(data, platform):
    """同时核对目标平台、文件格式和 CPU 类型，拒绝仅修改标签的原生库。"""
    if platform.startswith("linux_"):
        machine = {"linux_x86_64": b"\x3e\x00", "linux_aarch64": b"\xb7\x00"}[platform]
        ok = data[:4] == b"\x7fELF" and data[18:20] == machine
    elif platform == "win_amd64":
        offset = int.from_bytes(data[60:64], "little")
        ok = data[:2] == b"MZ" and data[offset:offset + 6] == b"PE\0\0\x64\x86"
    else:
        ok = platform == "macosx_14_0_arm64" and data[:8] == b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01"
    if not ok:
        raise ValueError("Unexpected binary for " + platform)


def record(info, files):
    """按归档内的实际文件生成 RECORD，校验表本身不计算摘要。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        writer.writerow([path, "sha256=" + digest, len(data)])
    writer.writerow([info + "RECORD", "", ""])
    return buf.getvalue().encode()


def write_wheel(folder, name, version, platform, files):
    """固定 ZIP 属性及条目顺序，按实际文件重新生成 WHEEL 和 RECORD。"""
    abi = python_abi()
    pure = "cp38-none-any" if abi == "cp38" else "py3-none-any"
    tag = pure if platform == "any" else f"{abi}-{abi}-{platform}"
    stem = f"{name}-{version}+alas2"
    info = stem + ".dist-info/"
    files[info + "WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: ALAS-Wheels\nRoot-Is-Purelib: {str(platform == 'any').lower()}\nTag: {tag}\n"
    ).encode()
    files[info + "RECORD"] = record(info, files)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{stem}-{tag}.whl"
    with zipfile.ZipFile(target, "w") as z:
        for path, data in sorted(files.items()):
            entry = zipfile.ZipInfo(path, (2026, 12, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    return target


def metadata(name, version, summary, dependencies):
    """声明针对 ALAS 验证的版本和依赖，保留原项目署名和许可文件。"""
    info = f"{name}-{version}+alas2.dist-info/"
    fields = ["Metadata-Version: 2.1", "Name: " + name, f"Version: {version}+alas2",
              "Summary: " + summary, f"Requires-Python: ==3.{sys.version_info.minor}.*"]
    fields.extend("Requires-Dist: " + dep for dep in dependencies)
    return info, {info + "METADATA": ("\n".join(fields) + "\n\n").encode()}


def compat(data):
    """只在 MXNet 内部适配 Python 3.12 和 NumPy 1.26，保持 NumPy 全局状态。"""
    updated = re.sub(rb"\b(_np|np|onp)\.bool\b", rb"\1.bool_", data)
    updated = updated.replace(b"from distutils.version import ", b"from packaging.version import Version as ")
    if updated != data:
        updated = b"# Modified by ALAS-Wheels for Python 3.12 and NumPy 1.26.\n" + updated
    return updated


def cv_licenses(platform):
    """OpenCV 也被静态链接进 MXNet，两份 wheel 都附带许可。"""
    with tarfile.open(fetch(CACHE, SOURCES["src"])) as t:
        root = t.next().name.split("/")[0]
        docs = {n: t.extractfile(root + "/" + n).read() for n in ("LICENSE.txt", "LICENSE-3RD-PARTY.txt")}
    if platform == "linux_x86_64":
        with tarfile.open(fetch(CACHE, SOURCES["ipp"])) as t:
            for n in ("EULA.txt", "third-party-programs.txt"):
                docs["ippicv/" + n] = t.extractfile("ippicv_lnx/" + n).read()
    if platform == "win_amd64":
        with zipfile.ZipFile(fetch(CACHE, SOURCES["ippwin"])) as z:
            for n in ("EULA.rtf", "third-party-programs.txt"):
                docs["ippicv/" + n] = z.read("ippicv_win/" + n)
    return docs


def mxnet(platform, module, licenses):
    """用同一份 Apache 源码提供 Python 绑定，导入时动态注册本机构建的算子。"""
    info, files = metadata("mxnet", "1.9.1", "Apache MXNet CPU with OpenBLAS for ALAS",
                           [NUMPY, "packaging>=20.9", "requests>=2.20,<3", "graphviz>=0.8.1,<0.9"])
    binary = module.read_bytes()
    check_arch(binary, platform)
    files["mxnet/" + module.name] = binary
    with tarfile.open(fetch(CACHE, SOURCES["mxnet"])) as t:
        for member in t:
            if not member.isfile():
                continue
            name = member.name.partition("/")[2]
            if name.startswith("python/mxnet/") and name.endswith(".py"):
                files[name[len("python/"):]] = compat(t.extractfile(member).read())
            if name in ("LICENSE", "NOTICE") or name.startswith("licenses/"):
                files[info + name] = t.extractfile(member).read()
    files[info + "licenses/swordfeng/LICENSE"] = fetch(CACHE / "swordfeng", SOURCES["swordlicense"]).read_bytes()
    files[info + "CHANGES.txt"] = (
        b"ALAS-Wheels applies swordfeng/mxnet-build rev1 C++ changes, builds a CPU-only library "
        b"with OpenBLAS + OpenCV, and updates Python bindings for Python 3.12 and NumPy 1.26.\n"
    )
    with tarfile.open(fetch(CACHE, SOURCES["openblas"])) as t:
        files[info + "licenses/OpenBLAS/LICENSE"] = t.extractfile(t.next().name.split("/")[0] + "/LICENSE").read()
    files.update({info + "licenses/OpenCV/" + n: data for n, data in licenses.items()})
    return write_wheel(DIST, "mxnet", "1.9.1", platform, files)


def opencv(platform, module, licenses):
    """添加本平台从源码构建的唯一 cv2 扩展。"""
    name = "opencv_python_headless"
    info, files = metadata(name, "4.11.0.86", "Headless OpenCV for ALAS", [NUMPY])
    binary = module.read_bytes()
    check_arch(binary, platform)
    files[module.name] = binary
    files.update({info + n: data for n, data in licenses.items()})
    return write_wheel(DIST, name, "4.11.0.86", platform, files)


def cnocr():
    """保留原始 CnOCR 代码和许可证，只声明运行 ALAS 的推理依赖。"""
    info, files = metadata("cnocr", "1.2.3.1", "CnOCR inference for ALAS (updated dependencies)",
                           ["mxnet==1.9.1+alas2", "opencv-python-headless==4.11.0.86+alas2",
                            NUMPY, "pillow>=10"])
    with zipfile.ZipFile(fetch(CACHE, SOURCES["cnocr"])) as z:
        files[info + "LICENSE"] = z.read("cnocr-1.2.3.1.dist-info/LICENSE")
        files.update({n: z.read(n) for n in z.namelist() if n.startswith("cnocr/") and not n.endswith("/")})
    return write_wheel(DIST, "cnocr", "1.2.3.1", "any", files)


def main():
    """打包当前架构的两份独立原生库和共用的 CnOCR。"""
    from compile_cv import target
    platform = target()
    native = Path("native")
    cv_dir = Path("opencv38") if python_abi() == "cp38" else native
    cv, = cv_dir.glob("cv2*.pyd" if sys.platform == "win32" else "cv2*.so")
    mx, = native.glob("libmxnet.*")
    licenses = cv_licenses(platform)
    wheels = [mxnet(platform, mx, licenses), opencv(platform, cv, licenses), cnocr()]
    for wheel in wheels:
        print(hashlib.sha256(wheel.read_bytes()).hexdigest(), wheel.name)
    if python_abi() == "cp312":
        import wheelhouse
        wheelhouse.main(wheels)
        wheelhouse.verify_offline()


if __name__ == "__main__":
    main()
