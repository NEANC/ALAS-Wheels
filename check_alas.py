"""执行锁定的 ALAS 上游用例，逐项区分缺图和实际回归。"""
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree


def check_suite(root, minimum, total):
    """精确限制可接受的缺图异常，并校验固定源码的收集数和通过数。"""
    cases = root.findall(".//testcase")
    failures = root.findall(".//failure")
    skipped = root.findall(".//skipped")
    passed = len(cases) - len(failures) - len(skipped) - len(root.findall(".//error"))
    print(f"ALAS: {passed} passed, {len(failures)} failed, {len(skipped)} skipped")
    for item in failures + skipped:
        expected = ("module.testing.screenshot.ScreenshotNotFound:" if item.tag == "failure"
                    else "Local screenshot fixture is unavailable:")
        if not item.get("message", "").startswith(expected):
            raise ValueError(item.get("message"))
    if len(cases) != total or passed < minimum or root.findall(".//error"):
        raise ValueError("ALAS test count or collection error")
    print("All non-passing cases require absent local screenshot fixtures.")


def main():
    """检查设备依赖、OCR 远程客户端和 PyAV 解码器，再运行全套公开用例。"""
    import adbutils
    import av
    import uiautomator2
    import zerorpc
    from build import CACHE, SOURCES

    zerorpc.Client(timeout=5).close()
    av.CodecContext.create("h264", "r")
    app = CACHE / ("AzurLaneAutoScript-" + SOURCES["alas"]["url"].split("/")[-1])
    report = Path("suite.xml").resolve()
    with Path("pytest.log").open("wb") as log:
        result = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short",
                                 "--junitxml=" + str(report), "tests"], cwd=app,
                                stdout=log, stderr=subprocess.STDOUT)
    if result.returncode not in (0, 1):
        raise SystemExit(result.returncode)
    check_suite(ElementTree.parse(report).getroot(), 1130, 1287)


if __name__ == "__main__":
    main()
