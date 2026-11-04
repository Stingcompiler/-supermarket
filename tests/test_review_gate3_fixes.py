"""إصلاحات بوابة المرحلة 3 (N-011). كُتبت لتفشل قبل الإصلاح (خطة المراجعة، القسم 6).

3-2 جلسة الجرد تقفل كل حركات أصنافها لا البيع وحده؛ 3-1 الرصيد الافتتاحي بتكلفة يحتاج
`purchase.manage`؛ 3-3 إعادة التسعير بمفتاح تكرار؛ 3-4 عكس التسعير يرفض ما تغيّر سعره بعدها؛
3-6 مرتجع عبوة من فاتورة كرتونة؛ 3-7 معتمد البيع بالسالب يُسجَّل في نتيجة الاعتماد وتدقيقه.
"""

import datetime as dt

import pytest
from django.test import Client
from django.utils import timezone

from backend.accounts.models import UserPermission
from backend.cash.models import Shift
from backend.catalog import reprice
from backend.catalog.models import BulkRepriceJob, PriceHistory, Product, ProductUnit
from backend.core.management.commands.rebuild_balances import rebuild
from backend.core.models import AuditEvent
from backend.inventory.models import Adjustment, InventoryCount, InventoryCountLine, StockBalance
from backend.parties.models import Supplier
from backend.purchases.models import Purchase, PurchaseLine
from backend.sales.models import Sale, SalesReturnLine
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument, PermissionDeniedError
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db

NOW = timezone.make_aware(dt.datetime(2026, 11, 4, 10, 0))


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def _post(c, url, body, key):
    return c.post(url, body, content_type="application/json", headers={"Idempotency-Key": key})


def _purchase(base, lines):
    supplier = Supplier.objects.create(name="شركة كنانة")
    p = Purchase.objects.create(
        supplier=supplier, invoice_date=dt.date(2026, 11, 3), created_by=base["users"]["owner"]
    )
    for i, (product, unit, qty, cost) in enumerate(lines, 1):
        PurchaseLine.objects.create(
            purchase=p, line_no=i, product=product, product_unit=unit, qty_milli=qty, unit_cost=cost
        )
    return p


def _shift(base):
    return Shift.objects.get(pk=P.open_shift(base["users"]["owner"], 0, "shf").document_id)


def _price(obj):
    obj.refresh_from_db()
    return obj.sale_price


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


# ---------- 3-2: الجرد يقفل كل حركات أصناف الجلسة ----------


def test_count_session_locks_all_stock_movements_not_only_sales(base):
    owner, sugar = base["users"]["owner"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 10_000, 1_000_000, "op")
    count = InventoryCount.objects.create(reference_at=NOW, reference_sequence=0, created_by=owner)
    InventoryCountLine.objects.create(
        count=count, product=sugar, system_qty_milli=10_000, counted_qty_milli=10_000
    )
    purchase = _purchase(base, [(sugar, None, 5_000, 1_200)])
    with pytest.raises(InvalidDocument, match="جلسة جرد"):
        P.post_purchase(owner, purchase.id, "pur-locked")
    adj = Adjustment.objects.create(
        product=sugar, qty_milli=-1_000, reason="damaged", created_by=owner
    )
    with pytest.raises(InvalidDocument, match="جلسة جرد"):
        P.post_adjustment(owner, adj.id, "adj-locked")
    with pytest.raises(InvalidDocument, match="جلسة جرد"):
        P.post_opening_stock(owner, sugar.id, 1_000, 1_000_000, "op-locked")
    assert StockBalance.objects.get(product=sugar).qty_milli == 10_000
    # العد = الرصيد: لا تسوية، والبضاعة التي لم تُستلم بعد لا تُشطب
    res = P.post_inventory_count(owner, count.id, "cnt", now=NOW)
    assert res.result["adjustments"] == []
    assert StockBalance.objects.get(product=sugar).qty_milli == 10_000
    # بعد الاعتماد يُقبل الشراء ويصبح الرصيد 15
    assert P.post_purchase(owner, purchase.id, "pur-after").result["number"] == "PUR-000001"
    assert StockBalance.objects.get(product=sugar).qty_milli == 15_000
    _ok()


# ---------- 3-1: الرصيد الافتتاحي بتكلفة من صلاحية المشتريات والتكلفة ----------


def test_opening_stock_with_cost_requires_purchase_manage(base):
    owner, manager, sugar = base["users"]["owner"], base["users"]["manager"], base["sugar"]
    with pytest.raises(PermissionDeniedError) as exc:
        P.post_opening_stock(manager, sugar.id, 1_000, 77_000, "op-mgr")
    assert exc.value.extra["permission"] == "purchase.manage"
    bal = StockBalance.objects.filter(product=sugar).first()
    assert bal is None or bal.qty_milli == 0
    UserPermission.objects.create(
        user=manager, permission_id="purchase.manage", granted=True, granted_by=owner
    )
    P.post_opening_stock(manager, sugar.id, 1_000, 77_000, "op-mgr-2")
    assert StockBalance.objects.get(product=sugar).avg_cost_milli == 77_000


def test_product_create_with_opening_cost_denied_to_manager_and_stock(base):
    from backend.accounts.models import User

    User.objects.create_user("stock", "المخزون", base["roles"]["stock"], "pw-stock")
    body = {
        "name_ar": "شاي",
        "sku": "TEA",
        "unit_name": "عبوة",
        "sale_price": 900,
        "opening_qty_milli": 1_000,
        "opening_cost_milli": 77_000,
    }
    for user in ("manager", "stock"):
        c = _client(user, password=f"pw-{user}")
        r = _post(c, "/api/products/", body, f"p-{user}")
        assert r.status_code == 403, r.content
        assert not Product.objects.filter(sku="TEA").exists()  # المعاملة كلها رجعت
        # دون رصيد افتتاحي يبقى إنشاء الصنف من صلاحية الكتالوج
        r = _post(
            c, "/api/products/", {**body, "sku": f"TEA-{user}", "opening_qty_milli": 0}, f"q-{user}"
        )
        assert r.status_code == 201, r.content


# ---------- 3-3: إعادة التسعير بمفتاح تكرار ----------


def test_bulk_reprice_is_idempotent_by_key(base):
    c = _client("owner", password="pw-owner")
    body = {"all": True, "mode": "percent", "value": 100, "rounding": 0}
    r1 = _post(c, "/api/reprice/jobs/", body, "rp-1")
    assert r1.status_code == 201, r1.content
    r2 = _post(c, "/api/reprice/jobs/", body, "rp-1")
    assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"]
    assert _price(base["sugar"]) == 1_650  # لا 1,815
    assert BulkRepriceJob.objects.count() == 1
    assert _post(c, "/api/reprice/jobs/", {**body, "value": 200}, "rp-1").status_code == 409
    # دون ترويسة (استدعاءات قائمة): عملية جديدة بمفتاح لمرة واحدة
    r4 = c.post("/api/reprice/jobs/", body, content_type="application/json")
    assert r4.status_code == 201 and _price(base["sugar"]) == 1_815
    assert BulkRepriceJob.objects.count() == 2
    # الخدمة مباشرة
    job = reprice.apply(
        base["users"]["owner"], {"all": True}, "percent", 100, idempotency_key="svc"
    )
    again = reprice.apply(
        base["users"]["owner"], {"all": True}, "percent", 100, idempotency_key="svc"
    )
    assert again.id == job.id and _price(base["sugar"]) == 1_997  # 1,815 × 1.1 مرة واحدة
    assert BulkRepriceJob.objects.count() == 3


# ---------- 3-4: عكس التسعير مع عملية لاحقة على نفس الأسعار ----------


def test_reprice_reverse_refuses_while_a_later_bulk_job_holds_the_prices(base):
    owner = base["users"]["owner"]
    sugar, carton, lentils = base["sugar"], base["sugar_carton"], base["lentils"]
    job1 = reprice.apply(owner, {"all": True}, "percent", 100)  # 1,650 / 18,700 / 2,640
    job2 = reprice.apply(owner, {"product_ids": [str(sugar.id)]}, "amount", 100)  # 1,750 / 19,900
    assert (_price(sugar), _price(carton), _price(lentils)) == (1_750, 19_900, 2_640)
    with pytest.raises(reprice.PricesChangedSince, match="سكر") as exc:
        reprice.reverse(owner, job1)
    assert {c["job_id"] for c in exc.value.changed} == {str(job2.id)}
    job1.refresh_from_db()
    assert job1.status == "applied"
    assert (_price(sugar), _price(carton), _price(lentils)) == (1_750, 19_900, 2_640)
    assert not PriceHistory.objects.filter(source="bulk_reversal").exists()
    # العكس بالترتيب المعاكس للتنفيذ يعيد كل شيء
    assert reprice.reverse(owner, job2) == 2
    assert (_price(sugar), _price(carton)) == (1_650, 18_700)
    assert reprice.reverse(owner, job1) == 3
    assert (_price(sugar), _price(carton), _price(lentils)) == (1_500, 17_000, 2_400)
    # تعديل فردي لاحق لا يمنع العكس: يُستبدل ويُسجَّل (السلوك القائم في test_phase3_core)
    job3 = reprice.apply(owner, {"all": True}, "percent", 100)
    Product.objects.filter(pk=lentils.pk).update(sale_price=2_700)
    assert reprice.reverse(owner, job3) == 3
    assert (_price(sugar), _price(carton), _price(lentils)) == (1_500, 17_000, 2_400)
    rev = PriceHistory.objects.get(
        bulk_job_id=job3.id, source="bulk_reversal", product=lentils, product_unit__isnull=True
    )
    assert (rev.old_price, rev.new_price) == (2_700, 2_400)


def test_reprice_reverse_api_reports_the_blocking_job(base):
    c = _client("owner", password="pw-owner")
    job1 = _post(
        c, "/api/reprice/jobs/", {"all": True, "mode": "percent", "value": 100}, "a"
    ).json()
    job2 = _post(
        c,
        "/api/reprice/jobs/",
        {"product_ids": [str(base["sugar"].id)], "mode": "amount", "value": 100},
        "b",
    ).json()
    r = c.post(f"/api/reprice/jobs/{job1['id']}/reverse/", {}, content_type="application/json")
    assert r.status_code == 409, r.content
    assert r.json()["error"] == "changed_since"
    assert {ch["job_id"] for ch in r.json()["changed"]} == {job2["id"]}
    assert "سكر" in r.json()["detail"]
    assert _price(base["lentils"]) == 2_640 and _price(base["sugar"]) == 1_750
    r = c.post(
        f"/api/reprice/jobs/{job2['id']}/reverse/",
        {"reason": "أولاً"},
        content_type="application/json",
    )
    assert r.status_code == 200 and r.json()["restored"] == 2
    r = c.post(
        f"/api/reprice/jobs/{job1['id']}/reverse/",
        {"reason": "ثانياً"},
        content_type="application/json",
    )
    assert r.status_code == 200 and r.json()["restored"] == 3
    assert _price(base["lentils"]) == 2_400 and _price(base["sugar"]) == 1_500


# ---------- 3-6: مرتجع عبوة من فاتورة كرتونة (أمر العمل، القسم 11) ----------


def test_return_single_pack_from_carton_sale(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    P.post_purchase(owner, _purchase(base, [(sugar, carton, 2_000, 12_000)]).id, "pur")
    shift = _shift(base)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[
                P.LineInput(
                    product_id=str(sugar.id), qty_milli=1_000, product_unit_id=str(carton.id)
                )
            ],
            payments=[P.PaymentInput(method="cash", amount=17_000)],
        ),
        "sale",
        now=NOW,
    )
    line = Sale.objects.get(pk=sale.document_id).lines.get()
    assert line.base_qty_milli == 12_000
    assert StockBalance.objects.get(product=sugar).qty_milli == 12_000

    def ret(key, base_qty, cash):
        return P.post_sales_return(
            owner,
            P.ReturnInput(
                sale_id=str(sale.document_id),
                lines=[P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=base_qty)],
                reason="عبوة تالفة",
                cash_refund=cash,
                shift_id=str(shift.id),
            ),
            key,
            now=NOW,
        )

    with pytest.raises(InvalidDocument, match="كمية صحيحة"):
        ret("ret-half", 500, 708)  # نصف عبوة لصنف غير موزون
    res = ret("ret-1", 1_000, 1_417)  # 17,000 ÷ 12 بتقريب نصف لأعلى
    assert res.result["total"] == 1_417
    assert StockBalance.objects.get(product=sugar).qty_milli == 13_000
    rl = SalesReturnLine.objects.get()
    assert rl.base_qty_milli == 1_000 and rl.cost_milli == 1_000_000 and rl.amount == 1_417
    with pytest.raises(InvalidDocument, match="القابلة للرد"):
        ret("ret-2", 12_000, 17_000)  # بقيت 11 عبوة فقط
    assert ret("ret-3", 11_000, 15_583).result["total"] == 15_583
    assert StockBalance.objects.get(product=sugar).qty_milli == 24_000
    with pytest.raises(InvalidDocument, match="القابلة للرد"):
        ret("ret-4", 1_000, 1_417)
    _ok()


def test_return_in_sale_unit_still_accepted(base):
    """الاستدعاء القائم بكمية وحدة البيع يبقى يعمل، والمتبقي يُحسب بالوحدة الأساسية."""
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    P.post_purchase(owner, _purchase(base, [(sugar, carton, 2_000, 12_000)]).id, "pur")
    shift = _shift(base)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[
                P.LineInput(
                    product_id=str(sugar.id), qty_milli=2_000, product_unit_id=str(carton.id)
                )
            ],
            payments=[P.PaymentInput(method="cash", amount=34_000)],
        ),
        "sale",
        now=NOW,
    )
    line = Sale.objects.get(pk=sale.document_id).lines.get()
    res = P.post_sales_return(
        owner,
        P.ReturnInput(
            sale_id=str(sale.document_id),
            lines=[P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=1_000)],
            reason="كرتونة كاملة",
            cash_refund=17_000,
            shift_id=str(shift.id),
        ),
        "ret-c",
        now=NOW,
    )
    assert res.result["total"] == 17_000
    rl = SalesReturnLine.objects.get()
    assert (rl.qty_milli, rl.base_qty_milli) == (1_000, 12_000)
    assert StockBalance.objects.get(product=sugar).qty_milli == 12_000
    _ok()


# ---------- 3-7: معتمد البيع بالسالب يُسجَّل في المستند وتدقيقه ----------


def test_negative_stock_approver_recorded_in_result_and_audit(base):
    owner, manager, sugar = base["users"]["owner"], base["users"]["manager"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 1_000, 1_000_000, "op")
    base["store"].allow_negative_stock = True
    base["store"].save()
    shift = _shift(base)
    res = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=3_000)],
            payments=[P.PaymentInput(method="cash", amount=4_500)],
            approved_by_id=str(manager.id),
        ),
        "neg",
        now=NOW,
    )
    assert res.result["negative_stock_approved_by"] == str(manager.id)
    assert res.result["negative_stock_products"] == ["سكر 1 كجم"]
    ev = AuditEvent.objects.get(action="sale.post", target_id=res.document_id)
    assert ev.payload["negative_stock_approved_by"] == str(manager.id)
    # بيع بلا سالب لا يحمل المفتاح ولو وُجد معتمد
    P.post_purchase(owner, _purchase(base, [(sugar, None, 10_000, 1_000)]).id, "pur")
    res2 = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=1_000)],
            payments=[P.PaymentInput(method="cash", amount=1_500)],
            approved_by_id=str(manager.id),
        ),
        "pos",
        now=NOW,
    )
    assert "negative_stock_approved_by" not in res2.result
    assert ProductUnit.objects.count() == 1  # لا أثر جانبي
