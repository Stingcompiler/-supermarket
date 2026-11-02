"""لقطة SQLite عبر Backup API (لا نسخ الملف الحي) مع فحوص السلامة."""

import sqlite3
from pathlib import Path

from .errors import CorruptArchiveError


def snapshot_database(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    for leftover in (dest, Path(str(dest) + "-wal"), Path(str(dest) + "-shm")):
        leftover.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=10)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    check_integrity(dest)


def check_integrity(path: Path) -> None:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise CorruptArchiveError(f"تعذر فتح القاعدة: {exc}") from exc
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise CorruptArchiveError(f"فحص سلامة القاعدة فشل: {result}")
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise CorruptArchiveError(f"مفاتيح أجنبية مكسورة: {len(fk)}")
    except sqlite3.Error as exc:  # ملف ليس قاعدة أصلاً، أو تالف بما يمنع القراءة
        raise CorruptArchiveError(f"الملف ليس قاعدة SQLite سليمة: {exc}") from exc
    finally:
        conn.close()


def read_last_sequence(path: Path) -> int:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT last FROM core_sequence WHERE scope='global'").fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
