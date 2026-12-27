"""为 ALAS 打包经过校验的 OpenCV 扩展和 MXNet CPU 运行库。"""
import base64
import csv
import hashlib
import io
import json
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
REMOVED = {"mxnet/libiomp5.so", "mxnet/libmkldnn.so.0", "mxnet/libmklml_intel.so"}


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


def write_wheel(folder, name, version, platform, files):
    """固定 ZIP 属性及条目顺序，按实际文件重新生成 WHEEL 和 RECORD。"""
    tag = "cp38-cp38-" + platform
    stem = f"{name}-{version}+alas2"
    info = stem + ".dist-info/"
    files[info + "WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: ALAS trial\nRoot-Is-Purelib: false\nTag: {tag}\n"
    ).encode()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        writer.writerow([path, "sha256=" + digest, len(data)])
    writer.writerow([info + "RECORD", "", ""])
    files[info + "RECORD"] = buf.getvalue().encode()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{stem}-{tag}.whl"
    with zipfile.ZipFile(target, "w") as z:
        for path, data in sorted(files.items()):
            entry = zipfile.ZipInfo(path, (2026, 12, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    return target


def contents(path, name, version, include_code=False, omit=()):
    """保留上游声明和许可证，替换版本号，过滤只适用于原包的记录。"""
    files = {}
    with zipfile.ZipFile(path) as original:
        if not set(omit).issubset(original.namelist()):
            raise ValueError("Missing expected libraries")
        for n in sorted(original.namelist()):
            if n.endswith("/") or n in omit:
                continue
            if ".dist-info/" in n:
                suffix = n.split(".dist-info/")[1]
                if suffix in ("WHEEL", "RECORD", "metadata.json"):
                    continue
                data = original.read(n)
                if suffix == "METADATA":
                    data = data.replace(b"\r\n", b"\n")
                    before = f"Version: {version}\n".encode()
                    if before not in data:
                        raise ValueError("Unexpected package version")
                    data = data.replace(before, f"Version: {version}+alas2\n".encode(), 1)
                files[f"{name}-{version}+alas2.dist-info/{suffix}"] = data
            elif include_code:
                files[n] = original.read(n)
    return files


def mxnet(platform):
    """仅对 Linux x86-64 的 1.6.0 删除未加载的三份 Intel 库。"""
    upstream = fetch(CACHE, SOURCES[platform])
    original = platform == "linux_x86_64"
    version = "1.6.0" if original else "1.9.1"
    files = contents(upstream, "mxnet", version, True, REMOVED if original else ())
    library = next(data for path, data in files.items()
                   if path.endswith(("/libmxnet.so", "/libmxnet.dll", "/libmxnet.dylib")))
    check_arch(library, platform)
    if not original:
        for key in ("mxlicense", "mxnotice"):
            text = fetch(CACHE, SOURCES[key])
            files["mxnet/" + text.name] = text.read_bytes()
        if platform.startswith(("win_", "macosx_")):
            files["mxnet/licenses/swordfeng/LICENSE"] = fetch(
                CACHE / "swordfeng", SOURCES["swordlicense"]
            ).read_bytes()
    return write_wheel(DIST, "mxnet", version, platform, files)


def opencv(platform, module):
    """使用上游元数据和新编译的唯一扩展，随 IPP 分发相应许可。"""
    version = "4.7.0.72"
    name = "opencv_python_headless"
    info = f"{name}-{version}+alas2.dist-info/"
    files = contents(fetch(CACHE, SOURCES["cv"]), name, version)
    binary = module.read_bytes()
    check_arch(binary, platform)
    # 保留首发 Linux wheel 的 RECORD 顺序。
    files[info + "WHEEL"] = b""
    files[module.name] = binary
    if platform == "linux_x86_64":
        with tarfile.open(fetch(CACHE, SOURCES["ipp"])) as t:
            for n in ("EULA.txt", "third-party-programs.txt"):
                files[info + "ippicv/" + n] = t.extractfile("ippicv_lnx/" + n).read()
    if platform == "win_amd64":
        with zipfile.ZipFile(fetch(CACHE, SOURCES["ippwin"])) as z:
            for n in ("EULA.rtf", "third-party-programs.txt"):
                files[info + "ippicv/" + n] = z.read("ippicv_win/" + n)
    return write_wheel(DIST, name, version, platform, files)


def main():
    """生成同一目标的两份 wheel 和对应校验文件。"""
    if sys.version_info[:2] != (3, 8):
        raise SystemExit("CPython 3.8 required")
    from compile_cv import compile_cv, target
    platform = target()
    wheels = [mxnet(platform), opencv(platform, compile_cv(platform))]
    checks = "".join(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n" for p in wheels)
    (DIST / "SHA256SUMS").write_bytes(checks.encode())
    print(checks)


if __name__ == "__main__":
    main()
