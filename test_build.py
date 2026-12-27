"""验证产物内容与标签，防止跨架构误打包。"""
import base64
import csv
import hashlib
import io
import tarfile
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.error import HTTPError
from pathlib import Path

import build
import compile_cv


class WheelTests(unittest.TestCase):
    native = "cp38-cp38" if sys.version_info[:2] == (3, 8) else "cp312-cp312"
    pure = "cp38-none-any" if sys.version_info[:2] == (3, 8) else "py3-none-any"

    def test_record_and_version(self):
        """变更元数据和原生文件后，所有 RECORD 摘要必须仍然准确。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = build.write_wheel(
                Path(tmp), "mxnet", "1.9.1", "win_amd64",
                {"mxnet/libmxnet.dll": b"payload", "mxnet-1.9.1+alas2.dist-info/METADATA": b"Version: 1.9.1+alas2\n"},
            )
            self.assertEqual(path.name, f"mxnet-1.9.1+alas2-{self.native}-win_amd64.whl")
            with zipfile.ZipFile(path) as z:
                info = "mxnet-1.9.1+alas2.dist-info/"
                self.assertIn(f"Tag: {self.native}-win_amd64\n".encode(), z.read(info + "WHEEL"))
                rows = list(csv.reader(io.StringIO(z.read(info + "RECORD").decode())))
                self.assertCountEqual(z.namelist(), [r[0] for r in rows])
                self.assertEqual(rows[-1], [info + "RECORD", "", ""])
                for name, checksum, size in rows[:-1]:
                    data = z.read(name)
                    self.assertEqual(int(size), len(data))
                    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
                    self.assertEqual(checksum, "sha256=" + digest.decode().rstrip("="))

    def test_wrong_machine(self):
        """禁止把 x86-64 的 ELF 发布给 AArch64。"""
        elf = b"\x7fELF" + bytes(14) + b"\x3e\x00"
        build.check_arch(elf, "linux_x86_64")
        with self.assertRaises(ValueError):
            build.check_arch(elf, "linux_aarch64")

    def test_corruption(self):
        """拒绝内容与锁定值不同的缓存文件。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input"
            path.write_bytes(b"broken")
            with self.assertRaises(ValueError):
                build.fetch(Path(tmp), {"url": "https://example.org/input", "sha256": "0" * 64})

    def test_cnocr(self):
        """CnOCR 只保留纯 Python 标签，依赖允许解析同批次的 MXNet。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upstream.whl"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("cnocr/__init__.py", b"")
                z.writestr("cnocr-1.2.3.1.dist-info/LICENSE", b"license")
                z.writestr("cnocr-1.2.3.1.dist-info/METADATA", b"Name: cnocr\r\nVersion: 1.2.3.1\r\n")
            with patch("build.DIST", Path(tmp)), patch("build.fetch", return_value=path):
                wheel = build.cnocr()
            self.assertTrue(wheel.name.endswith(f"-{self.pure}.whl"))
            with zipfile.ZipFile(wheel) as z:
                info = "cnocr-1.2.3.1+alas2.dist-info/"
                self.assertIn(b"Root-Is-Purelib: true", z.read(info + "WHEEL"))
                self.assertIn(b"Requires-Dist: mxnet==1.9.1+alas2", z.read(info + "METADATA"))
                expected = f"Requires-Python: ==3.{sys.version_info.minor}.*"
                self.assertIn(expected.encode(), z.read(info + "METADATA"))
                self.assertEqual(z.read(info + "LICENSE"), b"license")

    def test_mx_compat(self):
        """仅修改已删除的 NumPy 别名和 distutils 导入，避免覆盖用户全局状态。"""
        src = b"from distutils.version import StrictVersion\na = _np.bool, onp.bool, np.bool_\n"
        patched = build.compat(src)
        self.assertIn(b"from packaging.version import Version as StrictVersion", patched)
        self.assertIn(b"_np.bool_, onp.bool_, np.bool_", patched)

    @patch("build.time.sleep")
    @patch("build.urlopen")
    def test_transient_download(self, get, sleep):
        """只重试限流和服务器错误，不重试校验失败。"""
        url = "https://example.org/test"
        spec = {"url": url, "sha256": hashlib.sha256(b"ok").hexdigest()}
        error = HTTPError(url, 503, "busy", {}, None)
        with tempfile.TemporaryDirectory() as tmp:
            get.side_effect = [error, io.BytesIO(b"ok")]
            self.assertEqual(build.fetch(Path(tmp), spec).read_bytes(), b"ok")
            self.assertEqual(get.call_count, 2)
        with tempfile.TemporaryDirectory() as tmp:
            get.side_effect = [io.BytesIO(b"changed")]
            with self.assertRaises(ValueError):
                build.fetch(Path(tmp), spec)
            self.assertEqual(get.call_count, 3)

    @patch("compile_cv.cmake")
    @patch("compile_cv.unpack")
    def test_portable_blas(self, unpack, cmake):
        """通用 BLAS 代码不能按编译机的 AVX-512 指令集生成。"""
        for platform in ("linux_x86_64", "win_amd64", "linux_aarch64"):
            compile_cv.compile_blas(platform)
            flags = cmake.call_args.args[2]
            self.assertIn("-DDYNAMIC_ARCH=ON", flags)
            if platform == "linux_aarch64":
                self.assertNotIn("-DTARGET=CORE2", flags)
            else:
                self.assertIn("-DTARGET=CORE2", flags)
                self.assertIn("-DNO_AVX512=1", flags)

    @patch("compile_cv.sys.platform", "win32")
    def test_windows_mxnet_headers(self):
        """Windows 源码只展开可用头文件，禁用的 oneDNN 不应引入失效链接。"""
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "mx.tar"
            with tarfile.open(archive, "w") as tar:
                tar.addfile(tarfile.TarInfo("mx/include/mxnet/base.h"))
                link = tarfile.TarInfo("mx/include/mkldnn/dnnl.h")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../3rdparty/mkldnn/include/dnnl.h"
                tar.addfile(link)
            with patch("compile_cv.ROOT", Path(tmp)), patch("compile_cv.fetch", return_value=archive):
                source = compile_cv.unpack("mxnet")
                self.assertTrue((source / "include/mxnet/base.h").is_file())
                self.assertFalse((source / "include/mkldnn/dnnl.h").is_symlink())

    @patch("compile_cv.sys.platform", "win32")
    @patch("compile_cv.cmake")
    @patch("compile_cv.prepare_mxnet")
    def test_windows_mxnet_crt(self, prepare, cmake):
        """Windows 绑定和静态图像库要使用相同的动态 C 运行库。"""
        with tempfile.TemporaryDirectory() as tmp, patch("compile_cv.ROOT", Path(tmp)):
            folder = Path(tmp) / "mx-build"
            folder.mkdir()
            (folder / "libmxnet.dll").touch()
            compile_cv.compile_mxnet()
            flags = cmake.call_args.args[2]
            self.assertIn("-DCMAKE_BUILD_TYPE=Release", flags)
            self.assertIn("-DMXNET_FORCE_SHARED_CRT=ON", flags)
            self.assertIn("-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL", flags)

    def test_target_abi(self):
        """仅接受两个指定的 CPython 版本，避免错标原生模块。"""
        self.assertTrue(compile_cv.ROOT.is_absolute())
        self.assertEqual(compile_cv.python_abi((3, 8)), "cp38")
        self.assertEqual(compile_cv.python_abi((3, 12)), "cp312")
        with self.assertRaises(ValueError):
            compile_cv.python_abi((3, 11))
