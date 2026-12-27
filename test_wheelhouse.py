"""检查完整离线依赖的来源、裁剪边界和 wheel 文件格式。"""
import base64
import csv
import hashlib
import io
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

import build
import wheelhouse


class RuntimeTests(unittest.TestCase):
    def test_locked_targets(self):
        """每个平台只使用一份同名包，包括对应架构的原生库。"""
        for target in ("linux_x86_64", "linux_aarch64", "macosx_14_0_arm64", "win_amd64"):
            items = wheelhouse.inputs(target)
            self.assertEqual(len(items), 74 if target == "win_amd64" else 72)
            for name, spec in items.items():
                self.assertRegex(spec["sha256"], "^[0-9a-f]{64}$")
                self.assertTrue(spec["url"].startswith(("https://files.pythonhosted.org/packages/",
                                                        "https://github.com/NEANC/ALAS-Wheels/releases/")))
            for name in ("mxnet", "opencv-python-headless"):
                self.assertTrue(items[name]["url"].endswith(f"-cp312-cp312-{target}.whl"))
            self.assertEqual("cffi" in items, target == "win_amd64")
            self.assertTrue(items["pywebio"]["url"].endswith(".tar.gz"))
            self.assertTrue(items["onepush"]["url"].endswith(".whl"))
        with self.assertRaises(ValueError):
            wheelhouse.inputs("win_arm64")

    def test_slim_wheel(self):
        """保留测试工具、动态资源、许可、可执行位和依赖，重新生成构建标签与校验表。"""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "numpy-1.0-cp312-cp312-win_amd64.whl"
            info = "numpy-1.0.dist-info/"
            metadata = b"Name: numpy\nVersion: 1.0\nRequires-Dist: abc\n\n"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr(info + "WHEEL", b"Wheel-Version: 1.0\nTag: cp312-cp312-win_amd64\n\n")
                z.writestr(info + "METADATA", metadata)
                z.writestr(info + "RECORD", b"outdated")
                z.writestr("numpy/_vendor/a-1.dist-info/WHEEL", b"nested")
                z.writestr(info + "licenses/tests/LICENSE", b"license")
                z.writestr("numpy/core/tests/test_example.py", b"example")
                z.writestr("numpy/testing/__init__.py", b"public")
                item = zipfile.ZipInfo("numpy/helper")
                item.external_attr = 0o100755 << 16
                z.writestr(item, b"program")
            result = wheelhouse.repack(source, Path(tmp), "numpy")
            self.assertEqual(result.name, "numpy-1.0-1alas-cp312-cp312-win_amd64.whl")
            with zipfile.ZipFile(result) as z:
                self.assertEqual(z.read(info + "METADATA"), metadata)
                self.assertIn(b"Build: 1alas", z.read(info + "WHEEL"))
                self.assertNotIn("numpy/core/tests/test_example.py", z.namelist())
                self.assertIn("numpy/testing/__init__.py", z.namelist())
                self.assertEqual(z.read(info + "licenses/tests/LICENSE"), b"license")
                self.assertTrue(z.getinfo("numpy/helper").external_attr >> 16 & 0o111)
                rows = list(csv.reader(io.StringIO(z.read(info + "RECORD").decode())))
                self.assertCountEqual(z.namelist(), [r[0] for r in rows])
                self.assertEqual(rows[-1], [info + "RECORD", "", ""])
                for name, digest, size in rows[:-1]:
                    data = z.read(name)
                    actual = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                    self.assertEqual((digest, size), ("sha256=" + actual, str(len(data))))

    def test_resources(self):
        """避免把安卓设备文件、运行时工具和其他包的同名路径当作样例。"""
        self.assertTrue(wheelhouse.omit("imageio", "imageio/resources/images/chelsea.png"))
        self.assertTrue(wheelhouse.omit("scipy", "scipy/signal/tests/test_signal.py"))
        self.assertFalse(wheelhouse.omit("scipy", "scipy/signal/_signaltools.py"))
        self.assertFalse(wheelhouse.omit("uiautomator2cache", "cache/tests/app-uiautomator-test.apk"))
        self.assertFalse(wheelhouse.omit("gevent", "gevent/testing/__init__.py"))
        self.assertFalse(wheelhouse.omit("numpy", "numpy/lib/tests/LICENSE.txt"))

    def test_strip_only_reduces_elf(self):
        """剥离工具只处理 ELF，输出变大时继续使用原文件。"""
        with patch("wheelhouse.subprocess.run") as run:
            self.assertEqual(wheelhouse.strip_elf(b"MZdata"), b"MZdata")
            run.assert_not_called()
            self.assertEqual(wheelhouse.strip_elf(b"\x7fELFsmall"), b"\x7fELFsmall")
            run.assert_called_once()

    def test_installer(self):
        """按产物实算安装哈希，拒绝缺包、多包或版本标签冲突。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "sample_lib-1.0-1alas-py3-none-any.whl"
            path.write_bytes(b"test")
            expected = "sample-lib==1.0 --hash=sha256:" + hashlib.sha256(b"test").hexdigest() + "\n"
            self.assertEqual(wheelhouse.requirements(folder, {"sample-lib"}), expected)
            with self.assertRaises(ValueError):
                wheelhouse.requirements(folder, {"sample-lib", "missing"})
            (folder / "sample_lib-2.0-py3-none-any.whl").touch()
            with self.assertRaises(ValueError):
                wheelhouse.requirements(folder, {"sample-lib"})

    def test_original_wheel(self):
        """已发布的三个核心包使用锁定原件，重打包的第三方包有独立构建号。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "cnocr-1.2.3.1+alas2-py3-none-any.whl"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr("cnocr/__init__.py", b"content")
            url = "https://github.com/NEANC/ALAS-Wheels/releases/download/cp312-alas2/" + source.name
            spec = {"url": url, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
            with patch("wheelhouse.CACHE", folder):
                dist = folder / "dist"
                dist.mkdir()
                result = wheelhouse.prepare("cnocr", spec, dist)
                self.assertEqual((dist / source.name).read_bytes(), source.read_bytes())
                self.assertEqual(result[-2:], (7, 7))
                spec["sha256"] = "0" * 64
                with self.assertRaises(ValueError):
                    wheelhouse.prepare("cnocr", spec, dist)

    def test_android_elf(self):
        """安卓端原生库属于设备资源，禁止用 Linux 主机工具修改。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "uiautomator2cache-1-py3-none-any.whl"
            lib = "uiautomator2cache/cache/minicap.so-arm/minicap.so"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr("uiautomator2cache-1.dist-info/WHEEL", b"Tag: py3-none-any\n")
                z.writestr("uiautomator2cache-1.dist-info/RECORD", b"")
                z.writestr(lib, b"\x7fELFandroid")
            with patch("wheelhouse.sys.platform", "linux"), patch("wheelhouse.strip_elf", return_value=b"") as strip:
                result = wheelhouse.repack(source, folder, "uiautomator2cache")
                strip.assert_not_called()
                with zipfile.ZipFile(result) as z:
                    self.assertEqual(z.read(lib), b"\x7fELFandroid")

    def test_use_local_build(self):
        """原生构建模式应直接复用本轮产物，不能用下载覆盖它们。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "cnocr-1.2.3.1+alas2-py3-none-any.whl"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr("cnocr/__init__.py", b"content")
            with patch("wheelhouse.DIST", folder), patch("wheelhouse.python_abi", return_value="cp312"), \
                    patch("wheelhouse.target", return_value="win_amd64"), patch("wheelhouse.fetch") as fetch, \
                    patch("wheelhouse.inputs", return_value={"cnocr": {"url": "https://example.org/" + source.name}}):
                wheelhouse.main([source])
                fetch.assert_not_called()
                self.assertIn("cnocr==1.2.3.1+alas2", (folder / "requirements.txt").read_text())
                self.assertIn(source.name, (folder / "sizes.csv").read_text())

    @unittest.skipUnless(shutil.which("uv"), "requires uv")
    @patch("wheelhouse.subprocess.run", partial(subprocess.run, capture_output=True))
    def test_missing_transitive(self):
        """同一空环境安装逻辑必须拒绝离线清单中漏掉的间接依赖。"""
        with tempfile.TemporaryDirectory() as tmp, patch("wheelhouse.DIST", Path(tmp)):
            folder = Path(tmp)
            pins = folder / "requirements.txt"
            for name, deps in (("consumer", ["support==1.0+alas2"]), ("support", [])):
                _, files = build.metadata(name, "1.0", "offline test", deps)
                files[name + ".py"] = b""
                build.write_wheel(folder, name, "1.0", "any", files)
                if name == "consumer":
                    pins.write_text(wheelhouse.requirements(folder, {"consumer"}), encoding="utf8")
                    with self.assertRaises(subprocess.CalledProcessError) as failed:
                        wheelhouse.verify_offline()
                    self.assertIn(b"support", failed.exception.stderr)
            pins.write_text(wheelhouse.requirements(folder, {"consumer", "support"}), encoding="utf8")
            wheelhouse.verify_offline()
