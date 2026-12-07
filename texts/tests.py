import importlib

from django.apps import apps
from django.test import TestCase

from texts.models import Text


class HospitalModeTextsTests(TestCase):
    def test_hospital_privacy_texts_exist_and_migration_is_idempotent(self):
        migration = importlib.import_module(
            "texts.migrations.0006_hospital_privacy_notice"
        )

        for slug in ("hospital-privacy-header", "hospital-privacy-text"):
            text = Text.objects.get(slug=slug)
            self.assertFalse(text.internal)
            self.assertTrue(text.context)
            for lang in ("en", "de", "fr", "it", "es", "pt"):
                self.assertTrue(getattr(text, f"content_{lang}"))

        # Customized content must survive re-running add_texts.
        Text.objects.filter(slug="hospital-privacy-header").update(
            content_de="Angepasster Titel"
        )
        migration.add_texts(apps, None)
        self.assertEqual(
            Text.objects.get(slug="hospital-privacy-header").content_de,  # ty: ignore[missing-attribute]
            "Angepasster Titel",
        )
