"""تسلسل عام لسجل الأسعار الجمعي: ترتيب عكس إعادة التسعير بالتسلسل لا بساعة الجهاز (3-N1)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_phase3_core")]

    operations = [
        migrations.AddField(
            model_name="pricehistory",
            name="sequence",
            field=models.BigIntegerField(blank=True, null=True),
        ),
    ]
