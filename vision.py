import re

import cv2
import mss
import numpy as np
import asyncio
import logging


def group(lines):
    groups = []
    for x, y, w, h, text in sorted(lines, key=lambda line: (line[1], line[0])):
        candidates = []
        for g in groups:
            l, top, r, bottom, parts, prev = g
            gap = y - bottom
            if (
                -min(prev, h) * 0.35 <= gap <= min(prev, h) * 0.6
                and min(prev, h) >= 0.78 * max(prev, h)
                and min(w, r - l) >= 0.58 * max(w, r - l)
                and not (
                    len(parts) == 1
                    and len(parts[0].split()) <= 2
                    and w > 1.35 * (r - l)
                )
                and (abs(l - x) < h * 0.85 or abs(l + r - 2 * x - w) < h * 1.3)
                and min(r, x + w) > max(l, x)
            ):
                candidates.append((gap + abs(l - x) * 0.15, len(candidates), g))
        if candidates:
            g = min(candidates)[2]
            g[0], g[2], g[3], g[5] = min(g[0], x), max(g[2], x + w), y + h, h
            g[4].append(text)
        else:
            groups.append([x, y, x + w, y + h, [text], h])
    return [((l, t, r - l, b - t), " ".join(parts)) for l, t, r, b, parts, _ in groups]


def capture(rect, *, chat_mode=False):
    with mss.MSS() as grabber:
        x, y, w, h = rect
        frame = np.asarray(grabber.grab((x, y, x + w, y + h)))
    if chat_mode:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2RGB)
    return cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY)


def chat_image(gray):
    enlarged = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    # Subtract the slowly varying scene, retaining thin strokes and small digits.
    background = cv2.GaussianBlur(enlarged, (0, 0), 5)
    return cv2.addWeighted(enlarged, 1.85, background, -0.85, -18)


def signature(gray):
    h, w = gray.shape
    return cv2.resize(gray, (min(w, 960), min(h, 540)), interpolation=cv2.INTER_AREA)


def difference(a, b):
    if a is None or a.shape != b.shape:
        return 1.0
    return (
        cv2.countNonZero(
            cv2.threshold(cv2.absdiff(a, b), 30, 255, cv2.THRESH_BINARY)[1]
        )
        / a.size
    )


async def native_lines(img, word_boxes=False):
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_language(Language("en-US"))
    if engine is None:
        raise RuntimeError("English OCR unavailable")
    h, w = img.shape
    with (
        DataWriter() as writer,
        SoftwareBitmap(BitmapPixelFormat.GRAY8, w, h) as bitmap,
    ):
        writer.write_bytes(img.tobytes())
        bitmap.copy_from_buffer(writer.detach_buffer())
        result = await engine.recognize_async(bitmap)
        lines = []
        for line in result.lines:
            if word_boxes:
                for word in line.words:
                    r = word.bounding_rect
                    lines.append(
                        ([[r.x, r.y], [r.x + r.width, r.y + r.height]], word.text, 1)
                    )
                continue
            words = [word.bounding_rect for word in line.words]
            if words:
                l, t = min(r.x for r in words), min(r.y for r in words)
                r, b = (
                    max(r.x + r.width for r in words),
                    max(r.y + r.height for r in words),
                )
                lines.append(([[l, t], [r, b]], line.text, 1))
        return lines


def windows_ocr(img, word_boxes=False):
    from winrt.runtime import init_apartment, uninit_apartment, MTA

    init_apartment(MTA)
    try:
        return asyncio.run(native_lines(img, word_boxes))
    finally:
        uninit_apartment()


class Vision:
    def __init__(self):
        self.ocr = None
        self.last = self.blocks = None
        self.native_failed = False

    def rapid(self, img):
        if self.ocr is None:
            from rapidocr_onnxruntime import RapidOCR

            self.ocr = RapidOCR(
                intra_op_num_threads=4,
                inter_op_num_threads=1,
                det_limit_type="max",
                det_limit_side_len=1920,
            )
        result, _ = self.ocr(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), use_cls=False)
        return result

    def scan(self, rect, region, force):
        gray = capture(rect)
        small = signature(gray)
        if not force and difference(self.last, small) * small.size < 12:
            return self.blocks
        self.blocks = group(self.read(gray, region))
        self.last = small
        return self.blocks

    def read(self, gray, region, fast=False, *, chat_mode=False):
        if chat_mode:
            img = chat_image(gray)
            scale = 2.0
        if fast and not self.native_failed:
            try:
                from winrt.windows.media.ocr import OcrEngine

                if not chat_mode:
                    scale = min(1.5, OcrEngine.max_image_dimension / max(gray.shape))
                    img = cv2.resize(
                        gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR
                    )
                    img = cv2.addWeighted(
                        img, 1.25, cv2.GaussianBlur(img, (0, 0), 1.2), -0.25, 0
                    )
                result = windows_ocr(img, word_boxes=chat_mode)
            except Exception as exc:
                logging.warning(
                    "Windows OCR unavailable, using RapidOCR: %s", type(exc).__name__
                )
                self.native_failed = True
        if (not fast or self.native_failed) and not chat_mode:
            scale = min(
                2 if region else 1.25, (1600 if region else 1920) / max(gray.shape)
            )
            img = cv2.resize(
                gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
            )
            img = cv2.addWeighted(img, 1.55, cv2.GaussianBlur(img, (0, 0), 1), -0.55, 0)
        if not fast or self.native_failed:
            result = self.rapid(img)
        lines = []
        for quad, raw, confidence in result or []:
            text = " ".join(raw.split())
            if chat_mode:
                if not text:
                    continue
            elif confidence < 0.64 or len(re.findall("[a-zA-Z]", text)) < 2:
                continue
            elif re.fullmatch(
                r"(?i)[\d.: /|+-]*(?:fps|ms|ping|gpu|cpu|hz)[\d.: /|+-]*", text
            ):
                continue
            x, y, w, h = cv2.boundingRect(np.array(quad, np.float32) / scale)
            lines.append((x, y, w, h, text))
        return lines
