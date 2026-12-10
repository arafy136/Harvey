"""Coverage for the opt-in Chrome-to-Harvey page connection."""
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.services.browser_capture import clean_capture, get_capture

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "browser_extension"))
from native_host import ALLOWED_ORIGIN, run


class BrowserCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "backend")
        self.env = patch.dict(os.environ, {"HARVEY_BROWSER_CAPTURE_DIR": self.temp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def message(self, payload, origin=ALLOWED_ORIGIN):
        encoded = json.dumps(payload).encode()
        output = io.BytesIO()
        run(io.BytesIO(struct.pack("=I", len(encoded)) + encoded), output, origin)
        result = output.getvalue()
        return json.loads(result[4:4 + struct.unpack("=I", result[:4])[0]])

    def test_selected_public_page_is_shared_without_query_or_fragment(self):
        result = self.message({"url": "https://example.com/services?token=private#x",
                               "title": "Example business", "selection": "Website design"})
        self.assertTrue(result["ok"])
        self.assertEqual(get_capture(), {"url": "https://example.com/services",
                                         "title": "Example business", "selection": "Website design"})

    def test_account_and_private_pages_are_rejected(self):
        for url in ("https://upwork.com/jobs", "https://www.linkedin.com/in/example",
                    "http://127.0.0.1:8000/private", "http://192.168.1.2/",
                    "http://localhost/test", "file:///private", "https://x@company.test/"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    clean_capture({"url": url, "title": "", "selection": ""})

    def test_other_extension_origin_and_unknown_fields_are_rejected(self):
        page = {"url": "https://example.com", "title": "Test", "selection": ""}
        self.assertFalse(self.message(page, "chrome-extension://other/")["ok"])
        self.assertIsNone(get_capture())
        self.assertFalse(self.message({**page, "cookie": "unwanted"})["ok"])

    def test_malformed_and_oversized_messages_are_rejected(self):
        output = io.BytesIO()
        run(io.BytesIO(struct.pack("=I", 50000)), output, ALLOWED_ORIGIN)
        self.assertFalse(json.loads(output.getvalue()[4:])["ok"])
        self.assertIsNone(get_capture())


if __name__ == "__main__":
    unittest.main()
