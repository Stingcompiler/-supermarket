# رفّ لإدارة المتاجر

تطبيق سطح مكتب أوفلاين لإدارة متجر واحد: pywebview + Django + Waitress + SQLite في حزمة PyInstaller
واحدة لكل نظام. الوثائق الحاكمة في `docs/`، والخطة وحالتها في `PLAN.md`.

> الحالة: المراحل 1–6 ودمج التصميم مكتوبة ومختبرة على macOS. **لم تُبنَ حزمة Windows ولم تُجرَّب بعد**،
> ولم تُجرَّب طابعة حرارية فعلية. التفاصيل في بند «الحالة» في `PLAN.md` وفي `KNOWN_LIMITS.md`.

## المتطلبات (جهاز التطوير)

| الأداة | الإصدار |
|---|---|
| uv | 0.12 أو أحدث (يثبّت Python 3.12 تلقائياً من `.python-version`) |
| Node | 22 LTS أو أحدث (لبناء الواجهة فقط) |
| macOS | `create-dmg` (`brew install create-dmg`) لبناء `.dmg` |
| Windows | Inno Setup 6، وملف WebView2 offline في `installer/redist/` |

## التشغيل للتطوير

```bash
uv sync
cd frontend && npm ci && npm run build && cd ..
uv run python launcher/main.py
```

يفتح نافذة التطبيق على مجلد البيانات الحقيقي للنظام. لمجلد مؤقت وطابعة ملف للتجربة:

```bash
RAF_DATA_DIR=/tmp/raf-dev RAF_PRINT_FILE_DIR=/tmp/raf-dev/prints uv run python launcher/main.py
```

تطوير الواجهة بخادم Vite (إعادة تحميل فورية):

```bash
RAF_DATA_DIR=/tmp/raf-dev RAF_DEV_ALLOW_NO_BOOT=1 uv run python backend/manage.py runserver 127.0.0.1:8000
cd frontend && npm run dev
```

`RAF_DEV_ALLOW_NO_BOOT=1` للتطوير فقط؛ لا يُضبط في الحزمة.

## متغيرات البيئة

| المتغير | الأثر |
|---|---|
| `RAF_DATA_DIR` | يتجاوز مجلد البيانات (الافتراضي: `%PROGRAMDATA%\RafStore\` على Windows، `~/Library/Application Support/RafStore/` على macOS) |
| `RAF_PRINT_FILE_DIR` | يضيف طابعة «ملف (اختبار)» تكتب بايتات ESC/POS إلى هذا المجلد |
| `RAF_SECRETS_BACKEND=memory` | مخزن أسرار في الذاكرة بدل Keychain / Credential Manager |
| `RAF_DEV_ALLOW_NO_BOOT=1` | يسمح بالطلبات بلا سر إقلاع (تطوير الواجهة فقط) |

## الاختبارات والفحوص

```bash
cd frontend && npm run build && cd ..
uv run pytest
uv run ruff check . && uv run ruff format --check .
cd frontend && npm run lint && npm run typecheck && npm test
```

اختبارات خدمة الواجهة تتطلب `frontend/dist` مبنية، وتفشل برسالة واضحة إن لم تكن.

الفحوص نفسها تعمل آلياً عند كل رفع إلى `main` وكل طلب دمج (`.github/workflows/checks.yml`):
الواجهة على Linux، والخادم على Windows.

## البناء

على النظام الهدف نفسه (لا بناء متقاطع):

```bash
uv run python build.py --smoke
```

- **macOS:** `dist/Raf.app` ثم `dist/Raf-<version>.dmg`.
- **Windows:** `dist/Raf/` ثم `installer/Output/RafSetup-<version>.exe`. ضع قبلها
  `MicrosoftEdgeWebView2RuntimeInstallerX64.exe` في `installer/redist/` (انظر README هناك).

`--smoke` يشغّل المنتَج المبني بوضع `--headless` على مجلد بيانات مؤقت، ويتحقق من `/health/`
والواجهة والتوقيع ثم الإغلاق النظيف. `--smoke-only` يكرر الفحص دون إعادة البناء.

## اختبارات يدوية موثّقة (المرحلة 1)

- **مخزن الأسرار:** على كل نظام:
  ```bash
  uv run python -c "from backend.platform import secrets as s; s.set('raf-selftest','قيمة'); print(s.get('raf-selftest')); print(s.delete('raf-selftest'))"
  ```
  المتوقع: `قيمة` ثم `True`، والقيمة تظهر مؤقتاً في Keychain Access / Credential Manager باسم الخدمة `RafStore`.
- **الفلاشة:**
  ```bash
  uv run python -c "from backend.platform import volumes; print(volumes.list_removable())"
  ```
  قبل التوصيل وبعده: يظهر الوسيط بمعرّف ثابت لا يتغير بإعادة التوصيل.
- **الطابعة الحرارية:** من صفحة الصحة: اختر الطابعة والمقاس ثم «طباعة فاتورة تجريبية». المرجع البصري
  للنتيجة في `docs/reference/receipt-test-58mm.png` و`receipt-test-80mm.png`.
- **بوابة Windows الكاملة:** `PLAN.md` القسم 2.5.

## الهيكل

```
backend/      Django: config وcore وplatform (طبقة النظام الوحيدة) وapi، وتطبيقات العمل:
              accounts catalog inventory parties sales purchases cash ledger backup printing alerts reports
              وservices/posting.py (أوامر الاعتماد: المسار الوحيد للكتابة التجارية)
frontend/     React + TS + Vite → dist/ تخدمه Django
launcher/     نقطة الدخول: قفل، سر إقلاع، Waitress، pywebview، إغلاق مرتب
installer/    Inno Setup لـWindows
tests/        pytest
build.py      بناء حزمة النظام الحالي
```

مدعوم من ستينج سيستم — Powered by Sting Systems
