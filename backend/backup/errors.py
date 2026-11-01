class BackupError(Exception):
    """فشل إنشاء أو قراءة أو استعادة نسخة. الرسالة عربية صالحة للعرض."""


class WrongKeyError(BackupError):
    pass


class CorruptArchiveError(BackupError):
    pass
