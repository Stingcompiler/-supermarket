from django.db import migrations


def forward(apps, schema_editor):
    from backend.accounts.permissions import seed

    seed(apps)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_seed_permissions")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
