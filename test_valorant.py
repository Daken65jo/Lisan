import ctypes as ct
import random
import io
import json
import unittest
import wave
from unittest.mock import Mock, patch, call

import numpy as np
import requests

import gaming_chat as chat
import winmm_recorder as mic
from vision import chat_image


class ValorantTests(unittest.TestCase):
    def test_rows_and_callouts(self):
        image = np.zeros((22, 100), dtype=np.uint8)
        image[:, 30:40] = 190
        enlarged = chat_image(image)
        self.assertEqual(enlarged.shape, (44, 200))
        self.assertGreater(enlarged.max(), 190)
        rows = chat.chat_rows(
            [
                (30, 1, 20, 10, "hi"),
                (5, 0, 20, 11, "Ace:"),
                (5, 20, 80, 10, "nice 1 :Ab01 da7m (Qö»Jl)"),
            ]
        )
        self.assertEqual(rows[0], "Ace: hi")
        self.assertEqual(chat.parse_line(rows[1]), ("Ab01 da7m", "nice 1"))
        self.assertEqual(chat.parse_line("hi :Abo1da7m (OÄJI)"), ("Abo1da7m", "hi"))
        for body in [
            "nt",
            "n1",
            "nice 1",
            "gg",
            "hi",
            "2 B",
            "1 hp",
            "3 mid",
            "A",
            "B",
            "C",
        ]:
            for raw in [
                f"(الفريق) Pl_01: {body}",
                f"{body} :Pl_01 (Qößll)",
                f"(Party) Pl_01: {body}",
            ]:
                self.assertEqual(chat.parse_line(raw), ("Pl_01", body))
        for raw in [
            ";d",
            "P9.+Jl",
            "tap-Jl",
            "ac",
            "Ace: ;d",
            "Ace: tap-Jl",
            "Ace:",
            "Abo1da7m",
            "Ace: مرحبا",
            "(الكل) مرحبا",
            "(Team) Ace",
        ]:
            self.assertIsNone(chat.parse_line(raw), raw)

    def test_numeric_second_read(self):
        vision = Mock(native_failed=False)
        vision.read.return_value = [
            (0, 0, 100, 10, "Abo1da7m: n1"),
            (0, 20, 100, 10, "Wrong: 1hp"),
        ]
        pairs = [("Abolda7m", "nl"), ("Other", "1 hp")]
        self.assertEqual(
            chat.check_digits(vision, None, pairs),
            [("Abo1da7m", "n1"), ("Other", "1 hp")],
        )

    def test_history(self):
        lines = [
            "hi :Abo1da7m (OÄJI)",
            "hi! :Ab01 da7m (Qö»Jl)",
            "nice 1 :Ab01 da7m (Qö»Jl)",
            "Abolda7m: nice1",
        ]
        pairs, seen = chat.fresh_lines(lines, [], 0)
        self.assertEqual(pairs, [("Abo1da7m", "hi"), ("Ab01 da7m", "nice 1")])
        self.assertEqual(chat.fresh_lines(lines, seen, 25)[0], [])
        self.assertFalse(chat.fresh_lines(["Wolf: hi"], seen, 10)[0])
        self.assertTrue(chat.fresh_lines(["Wolf: hi"], seen, 11)[0])
        pairs, seen = chat.fresh_lines(
            ["Player: rotate now", "Playerr: rotat now"], seen, 30
        )
        self.assertEqual(len(pairs), 1)
        rng = random.Random(42)
        lines = [
            "Ace: " + "".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=15))
            for _ in range(60)
        ]
        _, seen = chat.fresh_lines(lines, [], 50)
        self.assertEqual(len(seen), 50)
        self.assertEqual(
            chat.fresh_lines([lines[0], lines[-1]], seen, 51)[0],
            [chat.parse_line(lines[0])],
        )

    def test_busy_retry_and_backup(self):
        for status in (503, 429):
            response = requests.Response()
            response.status_code = status
            error = requests.HTTPError(response=response)
            with (
                patch("gaming_chat.generate", side_effect=error) as gen,
                patch("gaming_chat.time.sleep") as wait,
                patch(
                    "translate.gtx", side_effect=[["لقطة حلوة"], ["untranslated"]]
                ) as google,
            ):
                result = chat.translate_lines(
                    3,
                    "dummy",
                    ["nice 1 :Ab01 da7m (Qö»Jl)", "Wolf: untranslated", ";d", "tap-Jl"],
                )
                self.assertEqual(gen.call_count, 2)
                wait.assert_called_once_with(1.2)
                self.assertEqual(
                    google.call_args_list, [call(["nice 1"]), call(["untranslated"])]
                )
                self.assertEqual(len(result), 1)
                self.assertTrue(result[0]["fallback"])
                self.assertEqual(result[0]["player"], "Ab01 da7m")
                self.assertEqual(result[0]["arabic"], "لقطة حلوة")
            good = {
                "messages": [
                    dict(
                        player="changed",
                        original_en="changed",
                        arabic="اثنين في B",
                        slang_notes=[],
                    )
                ]
            }
            with (
                patch("gaming_chat.generate", side_effect=[error, good]) as gen,
                patch("gaming_chat.time.sleep"),
                patch("translate.gtx") as google,
            ):
                row = chat.translate_lines(3, "dummy", ["Ace01: 2 B"])[0]
                google.assert_not_called()
                self.assertEqual((row["player"], row["original_en"]), ("Ace01", "2 B"))
                self.assertEqual(
                    json.loads(gen.call_args.args[3][0]["text"])["new_lines"],
                    [dict(player="Ace01", message="2 B")],
                )


class WinMMTests(unittest.TestCase):
    def setUp(self):
        api = self.api = Mock()
        for op in (
            "waveInPrepareHeader",
            "waveInStart",
            "waveInStop",
            "waveInReset",
            "waveInUnprepareHeader",
            "waveInClose",
        ):
            getattr(api, op).return_value = 0

        def opened(handle, mapper, fmt, *args):
            handle._obj.value = 123
            f = fmt._obj
            self.assertEqual(
                (
                    f.wFormatTag,
                    f.nChannels,
                    f.nSamplesPerSec,
                    f.wBitsPerSample,
                    f.nAvgBytesPerSec,
                ),
                (1, 1, 16000, 16, 32000),
            )
            return 0

        def added(handle, header, size):
            header._obj.dwFlags = 0
            return 0

        api.waveInOpen.side_effect = opened
        api.waveInAddBuffer.side_effect = added
        self.recorder = mic.Recorder(api)

    def test_buffer_recycle_and_final_partial(self):
        r = self.recorder
        r.start()

        def complete(data):
            h = r.queue[0]
            ct.memmove(h.lpData, data, len(data))
            h.dwBytesRecorded = len(data)
            h.dwFlags = mic.WHDR_DONE

        first = b"\x01\x02" * 4000
        complete(first)
        r.drain()
        self.assertEqual(self.api.waveInAddBuffer.call_count, 9)
        complete(b"\x03\x04")
        with wave.open(io.BytesIO(r.stop()), "rb") as wav:
            self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 4001))
            self.assertEqual(wav.readframes(4001), first + b"\x03\x04")
        self.assertEqual(self.api.waveInUnprepareHeader.call_count, 8)
        self.api.waveInClose.assert_called_once()
        self.assertFalse(r.queue)

    def test_setup_error_cleanup(self):
        self.api.waveInPrepareHeader.side_effect = [0, 2]
        with self.assertRaisesRegex(mic.WinMMError, "waveInPrepareHeader"):
            self.recorder.start()
        self.api.waveInUnprepareHeader.assert_called_once()
        self.api.waveInClose.assert_called_once()
