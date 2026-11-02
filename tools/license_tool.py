"""أداة المالك لإصدار التراخيص (خارج التطبيق). المفتاح الخاص لا يدخل المستودع أبداً.

    # مرة واحدة: مفتاح جديد في مجلد خاص (فلاشة/خزنة)، ويُكتب المفتاح العام في التطبيق
    uv run python tools/license_tool.py keygen --out /path/to/private/folder

    # إصدار ترخيص لمتجر
    uv run python tools/license_tool.py sign --key /path/private/raf-license-private.pem \\
        --customer "اسم العميل" --store "اسم المتجر" --support-until 2027-11-01 \\
        [--installation <معرّف التثبيت من شاشة الترخيص>] --out store.raflicense
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import sys
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.licensing.license import FORMAT, KEY_FILE, canonical  # noqa: E402


def keygen(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    priv_path = out / "raf-license-private.pem"
    if priv_path.exists():
        sys.exit(f"يوجد مفتاح خاص مسبقاً: {priv_path} (لن يُستبدل)")
    if ROOT in priv_path.resolve().parents:
        sys.exit("لا تحفظ المفتاح الخاص داخل المستودع")
    key = Ed25519PrivateKey.generate()
    priv_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    priv_path.chmod(0o600)
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    KEY_FILE.write_text(base64.b64encode(pub).decode() + "\n", encoding="utf-8")
    print(f"المفتاح الخاص: {priv_path}\nالمفتاح العام كُتب في: {KEY_FILE}")


def sign(args) -> None:
    key = serialization.load_pem_private_key(Path(args.key).read_bytes(), password=None)
    payload = {
        "license_id": args.license_id or uuid.uuid4().hex,
        "customer": args.customer,
        "store_name": args.store,
        "edition": args.edition,
        "issued_at": dt.date.today().isoformat(),
        "support_until": args.support_until,
    }
    if args.installation:
        payload["installation_id"] = args.installation
    sig = key.sign(canonical(payload))
    doc = {"format": FORMAT, "payload": payload, "signature": base64.b64encode(sig).decode()}
    Path(args.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"كُتب الترخيص: {args.out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", required=True)
    s = sub.add_parser("sign")
    s.add_argument("--key", required=True)
    s.add_argument("--customer", required=True)
    s.add_argument("--store", required=True)
    s.add_argument("--edition", default="standard")
    s.add_argument("--support-until", default=None)
    s.add_argument("--installation", default=None)
    s.add_argument("--license-id", default=None)
    s.add_argument("--out", required=True)
    args = ap.parse_args()
    if args.cmd == "keygen":
        keygen(Path(args.out))
    else:
        sign(args)


if __name__ == "__main__":
    main()
