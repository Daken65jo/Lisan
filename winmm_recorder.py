"""In-memory mono PCM capture using the Windows default recording device."""

import ctypes as ct
from collections import deque
import io
import os
import wave

RATE = 16000
WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE = 1
WAVE_FORMAT_QUERY = 1
UINT = ct.c_uint32
WORD = ct.c_uint16
HANDLE = ct.c_void_p


class WaveFormat(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", WORD),
        ("nChannels", WORD),
        ("nSamplesPerSec", UINT),
        ("nAvgBytesPerSec", UINT),
        ("nBlockAlign", WORD),
        ("wBitsPerSample", WORD),
        ("cbSize", WORD),
    ]


class WaveHeader(ct.Structure):
    _fields_ = [
        ("lpData", ct.c_void_p),
        ("dwBufferLength", UINT),
        ("dwBytesRecorded", UINT),
        ("dwUser", ct.c_size_t),
        ("dwFlags", UINT),
        ("dwLoops", UINT),
        ("lpNext", ct.c_void_p),
        ("reserved", ct.c_size_t),
    ]


def native_api():
    api = ct.windll.winmm
    spec = {
        "waveInOpen": [
            ct.POINTER(HANDLE),
            UINT,
            ct.POINTER(WaveFormat),
            ct.c_size_t,
            ct.c_size_t,
            UINT,
        ],
        "waveInGetErrorTextW": [UINT, ct.c_wchar_p, UINT],
    }
    for op in ("waveInPrepareHeader", "waveInAddBuffer", "waveInUnprepareHeader"):
        spec[op] = [HANDLE, ct.POINTER(WaveHeader), UINT]
    for op in ("waveInStart", "waveInStop", "waveInReset", "waveInClose"):
        spec[op] = [HANDLE]
    for name, args in spec.items():
        fn = getattr(api, name)
        fn.argtypes = args
        fn.restype = UINT
    return api


def pcm_format():
    return WaveFormat(1, 1, RATE, RATE * 2, 2, 16, 0)


def encode_wav(pcm):
    if len(pcm) < 2 or len(pcm) % 2:
        raise ValueError("لم يُسجّل صوت صالح. تحقّق من إعدادات الميكروفون.")
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)
    return output.getvalue()


def open_microphone_settings():
    os.startfile("ms-settings:privacy-microphone")


class WinMMError(RuntimeError):
    def __init__(self, api, operation, code):
        self.code = code
        buf = ct.create_unicode_buffer(512)
        api.waveInGetErrorTextW(code, buf, len(buf))
        super().__init__(f"WinMM {operation} ({code}) — {buf.value}")


class Recorder:
    # Keep driver-owned memory alive even in the event of a driver cleanup failure.
    _retained = []

    def __init__(self, api=None):
        self.api = api if api is not None else native_api()
        self.handle = HANDLE()
        self.prepared = []
        self.queue = deque()
        self.pcm = bytearray()
        self.started = False

    def call(self, operation, *args):
        code = getattr(self.api, operation)(*args)
        if code:
            raise WinMMError(self.api, operation, code)

    def header_call(self, operation, header):
        self.call(operation, self.handle, ct.byref(header), ct.sizeof(header))

    def start(self):
        fmt = pcm_format()
        self.call(
            "waveInOpen", ct.byref(self.handle), WAVE_MAPPER, ct.byref(fmt), 0, 0, 0
        )
        try:
            # Two seconds of queued buffers. The UI drains them every 90 ms.
            for _ in range(8):
                data = ct.create_string_buffer(RATE // 2)
                header = WaveHeader(ct.addressof(data), len(data))
                self.header_call("waveInPrepareHeader", header)
                self.prepared.append((header, data))
                self.header_call("waveInAddBuffer", header)
                self.queue.append(header)
            self.call("waveInStart", self.handle)
            self.started = True
        except Exception:
            self.stop(discard=True)
            raise

    def drain(self, requeue=True):
        for _ in range(len(self.queue)):
            if not self.queue[0].dwFlags & WHDR_DONE:
                break
            header = self.queue.popleft()
            count = min(header.dwBytesRecorded, header.dwBufferLength)
            self.pcm.extend(ct.string_at(header.lpData, count))
            if requeue:
                header.dwBytesRecorded = 0
                self.header_call("waveInAddBuffer", header)
                self.queue.append(header)

    def stop(self, discard=False):
        if not self.handle:
            return None
        errors = []

        def cleanup(fn, *args):
            try:
                fn(*args)
            except WinMMError as exc:
                errors.append(exc)

        if self.started:
            cleanup(self.call, "waveInStop", self.handle)
        cleanup(self.call, "waveInReset", self.handle)
        if not discard:
            self.drain(False)
        for header, _ in self.prepared:
            cleanup(self.header_call, "waveInUnprepareHeader", header)
        cleanup(self.call, "waveInClose", self.handle)
        if errors and any(header.dwFlags & 0x10 for header, _ in self.prepared):
            self._retained.append(self.prepared)
        self.handle = HANDLE()
        self.prepared = []
        self.queue.clear()
        self.started = False
        pcm = self.pcm
        self.pcm = bytearray()
        if errors and not discard:
            raise errors[0]
        return None if discard else encode_wav(pcm)
