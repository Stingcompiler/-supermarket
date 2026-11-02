from django.db import migrations


def forward(apps, schema_editor):
    from backend.accounts.permissions import seed

    seed(apps)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0004_seed_phase3_permissions")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
