"""确保只有公开源码缺失的截图可以作为未覆盖用例。"""
import unittest
from xml.etree import ElementTree

from check_alas import check_suite


class SuiteTests(unittest.TestCase):
    def test_missing_data(self):
        """其他错误和缺失用例必须阻止发布。"""
        xml = ElementTree.fromstring("""
        <testsuite>
          <testcase/>
          <testcase><failure message="module.testing.screenshot.ScreenshotNotFound: missing"/></testcase>
          <testcase><skipped message="Local screenshot fixture is unavailable: image"/></testcase>
        </testsuite>""")
        check_suite(xml, 1, 3)
        with self.assertRaises(ValueError):
            check_suite(xml, 1, 4)
        xml.find("testcase/failure").set("message", "AttributeError")
        with self.assertRaises(ValueError):
            check_suite(xml, 1, 3)
