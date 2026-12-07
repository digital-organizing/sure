from django.db import migrations

SLUGS = ("hospital-privacy-header", "hospital-privacy-text")


def remove_texts(apps, schema_editor):
    apps.get_model("texts", "Text").objects.filter(slug__in=SLUGS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("texts", "0006_hospital_privacy_notice"),
    ]

    operations = [
        migrations.RunPython(remove_texts, migrations.RunPython.noop),
    ]
