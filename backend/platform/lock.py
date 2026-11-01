"""قفل نسخة واحدة لكل مجلد بيانات (portalocker على النظامين).

القفل يحرره نظام التشغيل تلقائياً عند موت العملية، فلا يبقى قفل يتيم بعد انهيار.
"""

import os
from pathlib import Path

import portalocker

from .paths import data_dir

LOCK_FILE_NAME = "raf.lock"
ALREADY_RUNNING_MESSAGE = "رفّ يعمل بالفعل على هذا الجهاز. أغلق النافذة المفتوحة أولاً."


class AlreadyRunningError(RuntimeError):
    pass


class InstanceLock:
    def __init__(self, directory: Path | None = None):
        self.path = (directory or data_dir()) / LOCK_FILE_NAME
        self._file = None

    @property
    def held(self) -> bool:
        return self._file is not None

    def acquire(self) -> "InstanceLock":
        if self._file is not None:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115 - يبقى مفتوحاً طوال التشغيل
        try:
            portalocker.lock(fh, portalocker.LOCK_EX | portalocker.LOCK_NB)
        except portalocker.exceptions.LockException as exc:
            fh.close()
            raise AlreadyRunningError(ALREADY_RUNNING_MESSAGE) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._file = fh
        return self

    def release(self) -> None:
        fh, self._file = self._file, None
        if fh is None:
            return
        try:
            portalocker.unlock(fh)
        finally:
            fh.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
