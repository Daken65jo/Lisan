"""Gemini tests use temporary settings, dummy keys and mocked HTTP responses."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

import requests
import win32crypt
from PySide6.QtCore import QSettings, QByteArray
from PySide6.QtWidgets import QApplication

import gemini
import translate
from main import Controller
from panel import Panel


class GeminiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = QSettings(str(Path(tmp.name) / "test.ini"), QSettings.IniFormat)
        self.store = store
        settings = patch("startup.settings", return_value=store)
        settings.start()
        self.addCleanup(settings.stop)

    def test_migrate_selection_and_model_fields(self):
        for old, new, index, label in [
            ("gemini-2.5-flash", "gemini-3.6-flash", 1, "Gemini 3.6 Flash"),
            (
                "gemini-2.5-flash-lite",
                "gemini-3.5-flash-lite",
                3,
                "Gemini 3.5 Flash-Lite",
            ),
        ]:
            self.store.setValue("engine", old)
            self.store.setValue("gemini_model", old)
            self.store.setValue("api/model_id", "models/" + old)
            first = Panel()
            self.assertEqual(first.engine.currentText(), label)
            self.assertEqual(self.store.value("engine", type=int), index)
            self.assertEqual(self.store.value("gemini_model"), new)
            self.assertEqual(self.store.value("api/model_id"), new)
            self.assertEqual(Panel().engine.currentIndex(), index)
        for i in (0, 1, 2, 3):
            self.store.setValue("engine", i)
            self.assertEqual(Panel().engine.currentIndex(), i)

    def test_saved_encrypted_key(self):
        self.store.setValue("engine", 3)
        encrypted = win32crypt.CryptProtectData(
            b" \r\n dummy-key\t\n", None, None, None, None, 0
        )
        self.store.setValue("secret1", QByteArray(encrypted))
        p = Panel()
        self.assertEqual(p.key.text(), "dummy-key")

        def stored():
            return win32crypt.CryptUnprotectData(
                bytes(self.store.value("secret1")), None, None, None, 0
            )[1]

        self.assertEqual(stored(), b"dummy-key")
        p.save_key(" \t updated-key \r\n")
        self.assertEqual(stored(), b"updated-key")
        p.engine.setCurrentIndex(1)
        self.assertEqual(p.key.text(), "updated-key")

    def test_model_urls_and_stripped_header(self):
        with patch("translate.requests.post") as post:
            parts = [
                {"thought": True, "text": "ignored"},
                {"text": '{"translations":["مرحبًا"]}'},
            ]
            post.return_value.json.return_value = {
                "candidates": [{"content": {"parts": parts}}]
            }
            for index, model in [(1, "gemini-3.6-flash"), (3, "gemini-3.5-flash-lite")]:
                self.assertEqual(
                    translate.remote(index, "\r\n dummy-key \t", ["Hello"]), ["مرحبًا"]
                )
                self.assertTrue(
                    post.call_args.args[0].endswith("/" + model + ":generateContent")
                )
                self.assertEqual(
                    post.call_args.kwargs["headers"], {"x-goog-api-key": "dummy-key"}
                )
            with self.assertRaises(ValueError):
                translate.remote(3, " \n\t", ["Hello"])
            self.assertEqual(post.call_count, 2)

    def test_connection_test_status(self):
        for code, reason, expected in [
            (400, "API_KEY_INVALID", "400 مفتاح غير صالح"),
            (400, "INVALID_ARGUMENT", "400 طلب غير صالح"),
            (403, "API_KEY_SERVICE_BLOCKED", "403 قيود المفتاح تمنع هذا الطلب"),
            (404, "NOT_FOUND", "404 النموذج غير متاح"),
            (429, "RESOURCE_EXHAUSTED", "429 تجاوز الحد المؤقت"),
            (503, "UNAVAILABLE", "503 الخدمة غير متاحة مؤقتًا"),
        ]:
            response = requests.Response()
            response.status_code = code
            response._content = json.dumps(
                {
                    "error": {
                        "message": "private-dummy-key",
                        "details": [{"reason": reason}],
                    }
                }
            ).encode()
            controller = Mock()
            with patch("translate.requests.post", return_value=response):
                Controller.service(
                    controller,
                    6,
                    3,
                    "dummy",
                )
            controller.tested.emit.assert_called_once_with(expected)
        response.status_code = 502
        response._content = b"<html>gateway</html>"
        self.assertTrue(
            gemini.connection_error(requests.HTTPError(response=response)).startswith(
                "502 "
            )
        )
        self.assertIn("مهلة", gemini.connection_error(requests.Timeout()))


if __name__ == "__main__":
    unittest.main()
