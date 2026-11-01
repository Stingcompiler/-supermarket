"""UUIDv7 (RFC 9562) — رتيب زمنياً، مع عدّاد يضمن الترتيب داخل نفس الميلي ثانية في العملية."""

import os
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def uuid7() -> uuid.UUID:
    global _last_ms, _counter
    with _lock:
        ms = time.time_ns() // 1_000_000
        if ms <= _last_ms:
            ms = _last_ms
            _counter += 1
            if _counter >= 1 << 12:  # امتلأ العدّاد: تقدّم ميلي ثانية
                ms += 1
                _counter = 0
        else:
            _counter = int.from_bytes(os.urandom(2), "big") >> 5  # 11 بت عشوائية بدءاً
        _last_ms = ms
        rand_a = _counter & 0x0FFF
        rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
        value = (ms & ((1 << 48) - 1)) << 80
        value |= 0x7 << 76
        value |= rand_a << 64
        value |= 0b10 << 62
        value |= rand_b
        return uuid.UUID(int=value)
