"""从锁定的源码和二进制包为 ALAS 构建 CPython 3.12 离线依赖。"""
import csv
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from build import DIST, fetch, python_abi, record
from compile_cv import target

CACHE = Path(".cache/inputs")


def inputs(platform):
    """按运行平台选择每个项目的唯一输入，拒绝未知目标和重复条目。"""
    if platform not in ("linux_x86_64", "linux_aarch64", "macosx_14_0_arm64", "win_amd64"):
        raise ValueError(platform)
    selected = {}
    for line in Path(__file__).with_name("runtime.lock").read_text("utf8").splitlines():
        name, targets, sha256, url = line.split()
        if targets == "all" or platform in targets.split(","):
            if name in selected:
                raise ValueError("Duplicate input: " + name)
            selected[name] = {"sha256": sha256, "url": url}
    return selected


def omit(package, path):
    """仅移除已确认不被 ALAS 使用的样例和单元测试，保留许可及运行时 testing 模块。"""
    if package == "imageio" and path.startswith("imageio/resources/images/"):
        return True
    parts = path.split("/")
    if ".dist-info" in parts[0] or parts[-1].upper().startswith(("LICENSE", "COPYING", "NOTICE")):
        return False
    return "tests" in parts and package in {
        "certifi", "colorama", "commonmark", "future", "gevent", "greenlet", "numpy",
        "psutil", "pyzmq", "retry", "scipy", "zope-interface",
    }


def strip_elf(data):
    """仅在 ELF 副本上剥离无用符号，保留动态链接表和体积较小的结果。"""
    if not data.startswith(b"\x7fELF"):
        return data
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "library.so"
        path.write_bytes(data)
        subprocess.run(["strip", "--strip-unneeded", str(path)], check=True)
        return path.read_bytes() if path.stat().st_size < len(data) else data


def repack(source, folder, package):
    """保留原始版本、依赖和兼容标签，给精简包单独标注构建号并重算 RECORD。"""
    name, version, *tags = source.name.split("-")
    if len(tags) != 3:
        raise ValueError("Unexpected upstream build tag: " + source.name)
    output = folder / "-".join([name, version, "1alas", *tags])
    with zipfile.ZipFile(source) as old:
        wheel, = (n for n in old.namelist() if n.count("/") == 1 and n.endswith(".dist-info/WHEEL"))
        info = wheel[:-len("WHEEL")]
        files = {}
        for item in old.infolist():
            path = item.filename
            if item.is_dir() or path == info + "RECORD" or omit(package, path):
                continue
            if path in (info + "RECORD.jws", info + "RECORD.p7s") or path in files:
                raise ValueError("Signed or duplicate entry: " + path)
            data = old.read(item)
            if sys.platform == "linux" and "linux" in tags[-1] and (path.endswith(".so") or ".so." in path):
                data = strip_elf(data)
            files[path] = data
        files[wheel] = files[wheel].rstrip() + b"\nBuild: 1alas\n"
        files[info + "RECORD"] = record(info, files)
        with zipfile.ZipFile(output, "w") as new:
            for path in sorted(files):
                entry = zipfile.ZipInfo(path, (2026, 12, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = old.getinfo(path).external_attr
                new.writestr(entry, files[path], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return output


def unpacked(wheel):
    """以归档成员的原始字节数统一计算体积，不计虚拟环境和字节码。"""
    with zipfile.ZipFile(wheel) as z:
        return sum(item.file_size for item in z.infolist())


def prepare(package, spec, folder, fresh=()):
    """校验每个输入，隔离构建源码归档，保留已验证的 ALAS 原生包和 CnOCR。"""
    local = folder / spec["url"].split("/")[-1]
    source = local if local in fresh else fetch(CACHE, spec)
    with tempfile.TemporaryDirectory() as tmp:
        wheel = source
        if source.suffix != ".whl":
            subprocess.run(["uv", "--no-config", "build", str(source), "--wheel", "--out-dir", tmp,
                            "--python", sys.executable, "--no-build-logs"], check=True,
                           env=dict(os.environ, SOURCE_DATE_EPOCH="1796083200"))
            wheel, = Path(tmp).glob("*.whl")
        if package in ("cnocr", "mxnet", "opencv-python-headless"):
            result = folder / wheel.name
            if wheel != result:
                shutil.copyfile(wheel, result)
        else:
            result = repack(wheel, folder, package)
        return (package, source.name, result.name, wheel.stat().st_size, result.stat().st_size,
                unpacked(wheel), unpacked(result))


def requirements(folder, expected):
    """生成可供 uv 校验的完整清单，禁止漏包、混入旧产物或重复分发。"""
    pins = {}
    for path in sorted(folder.glob("*.whl")):
        project, version, _ = path.name.split("-", 2)
        name = re.sub(r"[-_.]+", "-", project).lower()
        if name in pins:
            raise ValueError("Duplicate wheel: " + name)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        pins[name] = f"{name}=={version} --hash=sha256:{digest}\n"
    if pins.keys() != set(expected):
        raise ValueError("Wheel set mismatch: " + str(pins.keys() ^ set(expected)))
    return "".join(pins.values())


def main(fresh=()):
    """构建当前目标的完整 wheel 集合，汇总每个包的原始和精简体积。"""
    if python_abi() != "cp312":
        raise ValueError("CPython 3.12 required")
    platform = target()
    specs = inputs(platform)
    DIST.mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(prepare, name, spec, DIST, fresh) for name, spec in specs.items()]
        rows = [job.result() for job in jobs]
    (DIST / "requirements.txt").write_text(requirements(DIST, specs), encoding="utf8")
    with (DIST / "sizes.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("package", "input", "wheel", "zip_before", "zip_after", "bytes_before", "bytes_after"))
        writer.writerows(rows)
    if os.environ.get("GITHUB_ACTIONS"):
        for line in (DIST / "sizes.csv").read_text("utf8").splitlines():
            print("ALAS-SIZE", line)
    before, after = (sum(r[i] for r in rows) for i in (-2, -1))
    print(f"{platform}: {len(rows)} wheels, unpacked {before} -> {after} bytes, saved {before - after}")


def verify_offline():
    """使用另一份空环境离线安装，禁止 uv 使用缓存、索引或未记录的传递依赖。"""
    with tempfile.TemporaryDirectory() as tmp:
        env = str(Path(tmp) / "venv")
        uv = ["uv", "--no-config", "--offline", "--no-cache"]
        subprocess.run([*uv, "venv", "--python", sys.executable, env], check=True)
        subprocess.run([*uv, "pip", "install", "--python", env, "--no-index", "--only-binary", ":all:",
                        "--find-links", str(DIST), "--require-hashes", "-r", str(DIST / "requirements.txt")],
                       check=True)
        subprocess.run([*uv, "pip", "check", "--python", env], check=True)


if __name__ == "__main__":
    main()
    verify_offline()
