# N-022 (3-U2/3-U3): مرتجع الشراء بالوحدة الأساسية. المعتمد القائم يُملأ من كميته بوحدة الشراء
# ومعامل بند الشراء المثبَّت عند الاعتماد.

from django.db import migrations, models


def fill_base_qty(apps, schema_editor):
    Line = apps.get_model("purchases", "PurchaseReturnLine")
    rows = Line.objects.select_related("purchase_line").filter(purchase_return__status="posted")
    for rl in rows.iterator():
        rl.base_qty_milli = rl.qty_milli * rl.purchase_line.unit_factor_milli // 1000
        rl.save(update_fields=["base_qty_milli"])


class Migration(migrations.Migration):
    dependencies = [
        ("purchases", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchasereturnline",
            name="base_qty_milli",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="purchasereturnline",
            name="qty_milli",
            field=models.BigIntegerField(default=0),
        ),
        migrations.RunPython(fill_base_qty, migrations.RunPython.noop),
    ]
