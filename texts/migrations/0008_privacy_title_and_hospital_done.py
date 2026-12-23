import re

from django.conf import settings
from django.db import migrations

#: The privacy panel shows `privacy-header` as its title, so a bold first line
#: with the same title in the body showed it twice when the panel was opened.
LEADING_BOLD_LINE = re.compile(r"\A\s*\*\*[^*\r\n]+\*\*[ \t]*(\r?\n)+")

HOSPITAL_DONE_DE_OLD = (
    "Ihre Angaben wurden übermittelt. Sie können diese Seite nun schliessen."
)
HOSPITAL_DONE_DE_NEW = (
    "Deine Angaben wurden übermittelt. Du kannst diese Seite schliessen."
)


def languages():
    return [code for code, _name in settings.LANGUAGES]


def update_texts(apps, schema_editor):
    Text = apps.get_model("texts", "Text")

    privacy = Text.objects.filter(slug="client-phone-privacy").first()
    if privacy:
        for field in ["content"] + [f"content_{lang}" for lang in languages()]:
            value = getattr(privacy, field, None)
            if value:
                setattr(privacy, field, LEADING_BOLD_LINE.sub("", value, count=1))
        privacy.save()

    # Only where nobody changed the text in the admin yet.
    Text.objects.filter(
        slug="client-done-hospital-message", content_de=HOSPITAL_DONE_DE_OLD
    ).update(content_de=HOSPITAL_DONE_DE_NEW)


def restore_hospital_done(apps, schema_editor):
    Text = apps.get_model("texts", "Text")
    Text.objects.filter(
        slug="client-done-hospital-message", content_de=HOSPITAL_DONE_DE_NEW
    ).update(content_de=HOSPITAL_DONE_DE_OLD)


class Migration(migrations.Migration):
    dependencies = [
        ("texts", "0007_remove_hospital_privacy_texts"),
    ]

    operations = [
        migrations.RunPython(update_texts, restore_hospital_done),
    ]
