from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_user_theme")]

    operations = [
        migrations.AddField(
            model_name="role",
            name="discount_limit_permille",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
