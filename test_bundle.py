"""确认公开离线包与原生验证产物一致。"""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import bundle


class BundleTests(unittest.TestCase):
    def test_checked_files(self):
        """只收录通过校验的完整平台依赖和本轮报告，遇到不一致时停止。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            name = "sample-1-1alas-py3-none-any.whl"
            with zipfile.ZipFile(folder / name, "w") as wheel:
                wheel.writestr("sample.py", b"payload")
            size = (folder / name).stat().st_size
            log = ("prefix ALAS-SIZE package,input,wheel,zip_before,zip_after,bytes_before,bytes_after\n"
                   "prefix ALAS-SIZE sample,source.tar.gz," + name + f",200,{size},33,7\n")
            (folder / "secret.txt").write_text("private")
            with patch("bundle.inputs", return_value={"sample": {"url": "https://example.org/source.tar.gz"}}):
                result = bundle.pack(folder, "win_amd64", log)
                with zipfile.ZipFile(result) as z:
                    self.assertCountEqual(z.namelist(), [name, "requirements.txt", "sizes.csv"])
                    self.assertIn(b"sample==1 --hash=sha256:", z.read("requirements.txt"))
                for bad in ("", log.replace(",33,7", ",33,6"), log.replace("source.tar", "bad.tar")):
                    with self.assertRaises(ValueError):
                        bundle.pack(folder, "win_amd64", bad)
