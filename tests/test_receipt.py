"""الوحدة 1.8: مُرسِّم الإيصال. المراجعة البصرية: docs/reference/receipt-test-*.png."""

from datetime import datetime

import pytest

from backend.printing import receipt as r

NOW = datetime(2026, 11, 1, 21, 30)


@pytest.mark.parametrize("mm,width", [(58, 384), (80, 576)])
def test_bitmap_dimensions_and_not_blank(mm, width):
    img = r.render(r.sample_test_receipt(NOW), mm)
    assert img.mode == "1"
    assert img.width == width
    assert img.height > 300
    black = img.histogram()[0]
    assert 0.02 < black / (img.width * img.height) < 0.6


@pytest.mark.parametrize("mm", [58, 80])
def test_escpos_bytes(mm):
    img, data = r.build_test_receipt(mm, now=NOW)
    assert data.startswith(b"\x1b@")
    assert r.GS_RASTER in data
    width_bytes = img.width // 8
    idx = data.index(r.GS_RASTER)
    # GS v 0 m xL xH yL yH
    x_l, x_h = data[idx + 4], data[idx + 5]
    assert x_l + 256 * x_h == width_bytes
    assert b"\x1dV" in data  # قطع


def test_invalid_paper_rejected():
    with pytest.raises(ValueError):
        r.render(r.sample_test_receipt(NOW), 72)


def test_sample_is_marked_test_and_totals_consistent():
    data = r.sample_test_receipt(NOW)
    assert data.is_test
    assert len(data.lines) == 3
    assert data.total == sum(line.total for line in data.lines)
    for line in data.lines:
        assert isinstance(line.total, int) and isinstance(line.unit_price, int)


def test_money_and_qty_formatting():
    assert r.money(1234567) == "1,234,567"
    with pytest.raises(TypeError):
        r.money(12.5)
    assert r.qty(2000) == "2"
    assert r.qty(750) == "0.75"
    assert r.qty(1005) == "1.005"


def test_visual_forces_western_digits_and_mirrors_brackets():
    vis = r.visual("عدس (موزون) ١٢")
    assert "12" in vis and "١" not in vis
    # في RTL القوس الافتتاحي يُرسم على يسار الكلمة بعد الترتيب المرئي
    assert vis.index("(") < vis.index(")")


def test_marks_kept_for_placement():
    clusters = r._clusters(r.visual("رفّ"))
    assert any("ّ" in marks for _, marks in clusters)


def test_long_receipt_is_not_truncated():
    base = r.sample_test_receipt(NOW)
    lines = base.lines * 80  # 240 بنداً
    long = r.ReceiptData(
        store_name=base.store_name,
        issued_at=NOW,
        lines=lines,
        total=sum(line.total for line in lines),
        is_test=True,
    )
    img = r.render(long, 58)
    assert img.height > r.INITIAL_HEIGHT
    # التوقيع في الأسفل مرسوم فعلاً: آخر 60px ليست بيضاء بالكامل
    bottom = img.crop((0, img.height - 60, img.width, img.height))
    assert bottom.histogram()[0] > 0
