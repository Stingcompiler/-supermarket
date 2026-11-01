"""عبارة الاسترداد: 12 كلمة من قائمة BIP39 الإنجليزية (2048 كلمة) تُولَّد مرة وتُعرض مرة."""

import secrets
import unicodedata
from functools import cache

from backend.platform.paths import resource_dir

WORD_COUNT = 12
WORDLIST_PATH = ("backend", "backup", "bip39-english.txt")


@cache
def wordlist() -> tuple[str, ...]:
    text = resource_dir().joinpath(*WORDLIST_PATH).read_text(encoding="utf-8")
    words = tuple(w.strip() for w in text.splitlines() if w.strip())
    if len(words) != 2048:
        raise RuntimeError("قائمة الكلمات تالفة")
    return words


def generate() -> str:
    words = wordlist()
    return " ".join(secrets.choice(words) for _ in range(WORD_COUNT))


def normalize(phrase: str) -> str:
    """مسافات وأحرف صغيرة وNFKD: نفس العبارة بأي كتابة → نفس المفتاح."""
    return " ".join(unicodedata.normalize("NFKD", phrase).lower().split())


def is_valid(phrase: str) -> bool:
    words = normalize(phrase).split()
    valid = set(wordlist())
    return len(words) == WORD_COUNT and all(w in valid for w in words)
