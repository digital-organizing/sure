from django.db import migrations

TEXTS = {
    "cannot-publish-hospital-mode": {
        "context": "Backend error when attempting to publish results for a hospital-mode location",
        "internal": True,
        "content": {
            "en": "Results cannot be published to clients in hospital mode.",
            "de": "Im Spital-Modus können Ergebnisse nicht an Klientinnen und Klienten übermittelt werden.",
            "fr": "En mode hôpital, les résultats ne peuvent pas être transmis aux clients.",
            "it": "In modalità ospedale i risultati non possono essere trasmessi ai clienti.",
            "es": "En el modo hospital no se pueden publicar los resultados para los clientes.",
            "pt": "No modo hospitalar, os resultados não podem ser publicados para os clientes.",
        },
    },
    "save-results-and-close": {
        "context": "ResultView - Save button label in hospital mode",
        "internal": True,
        "content": {
            "en": "Save results & close case",
            "de": "Ergebnisse speichern & Fall schliessen",
            "fr": "Enregistrer les résultats et clôturer le cas",
            "it": "Salva i risultati e chiudi il caso",
            "es": "Guardar resultados y cerrar caso",
            "pt": "Guardar resultados e encerrar caso",
        },
    },
    "hospital-mode-internal-only": {
        "context": "CaseNoteComponent / DocumentUploadComponent - Hint when hospital mode is active",
        "internal": True,
        "content": {
            "en": "Hospital mode: notes and documents are internal only and are never visible to clients.",
            "de": "Spital-Modus: Notizen und Dokumente sind nur intern und für Klientinnen und Klienten nie sichtbar.",
            "fr": "Mode hôpital : les notes et documents sont uniquement internes et ne sont jamais visibles par les clients.",
            "it": "Modalità ospedale: note e documenti sono solo interni e non sono mai visibili ai clienti.",
            "es": "Modo hospital: las notas y documentos son solo internos y nunca son visibles para los clientes.",
            "pt": "Modo hospitalar: notas e documentos são apenas internos e nunca ficam visíveis para os clientes.",
        },
    },
    "client-done-hospital-message": {
        "context": "ClientDoneView (hospital mode). Optional {case_id}, e.g. 'Ihre Fallnummer: {case_id}'",
        "internal": False,
        "content": {
            "en": "Your answers have been submitted. You can now close this page.",
            "de": "Ihre Angaben wurden übermittelt. Sie können diese Seite nun schliessen.",
            "fr": "Vos réponses ont bien été transmises. Vous pouvez maintenant fermer cette page.",
            "it": "Le sue risposte sono state inviate. Ora può chiudere questa pagina.",
            "es": "Sus respuestas se han enviado. Ya puede cerrar esta página.",
            "pt": "As suas respostas foram enviadas. Pode agora fechar esta página.",
        },
    },
    "hospital-privacy-header": {
        "context": "Hospital-mode privacy header above submit button (wording to be confirmed by AHS)",
        "internal": False,
        "content": {
            "en": "How we protect your privacy",
            "de": "Wie wir deine Privatsphäre schützen",
            "fr": "Comment nous protégeons ta vie privée",
            "it": "Come proteggiamo la tua privacy",
            "es": "Cómo protegemos tu privacidad",
            "pt": "Como protegemos a tua privacidade",
        },
    },
    "hospital-privacy-text": {
        "context": "Hospital-mode consent notice above submit button (wording to be confirmed by AHS)",
        "internal": False,
        "content": {
            "en": "We may use and share your anonymized data to ensure the quality of our consultation services or with qualified and trustworthy third parties for scientific purposes. Anonymized data cannot be traced back to you. Further information can be found in our [privacy policy](https://aids.ch/en/privacy-policy/).\n\nBy submitting the questionnaire, you agree to this.",
            "de": "Wir können deine anonymisierten Daten nutzen, um die Qualität unserer Beratung sicherzustellen, und sie zu wissenschaftlichen Zwecken an qualifizierte und vertrauenswürdige Dritte weitergeben. Anonymisierte Daten lassen keinen Rückschluss auf dich zu. Weitere Infos findest du in unserer [Datenschutzerklärung](https://aids.ch/datenschutz/).\n\nMit dem Absenden des Fragebogens bist du damit einverstanden.",
            "fr": "Nous pouvons utiliser et transmettre tes données anonymisées afin de garantir la qualité de nos conseils ou à des tiers qualifiés et dignes de confiance à des fins scientifiques. Les données anonymisées ne permettent pas de t'identifier. Tu trouveras plus d'informations dans notre [déclaration de protection des données](https://aids.ch/fr/declaration-de-protection-des-donnees/).\n\nEn envoyant le questionnaire, tu acceptes cela.",
            "it": "Possiamo utilizzare e inoltrare i tuoi dati anonimizzati per assicurare la qualità della nostra consulenza o a terzi qualificati e affidabili per scopi scientifici. I dati anonimizzati non consentono di risalire alla tua persona. Ulteriori informazioni sono disponibili nella nostra [dichiarazione sulla protezione dei dati](https://aids.ch/it/protezione-dei-dati/).\n\nInviando il questionario acconsenti a questo.",
            "es": "Podemos utilizar y compartir tus datos anonimizados para garantizar la calidad de nuestro asesoramiento o cederlos con fines científicos a terceros cualificados y de confianza. Los datos anonimizados no permiten identificarte. Encontrarás más información en nuestra [política de privacidad](https://aids.ch/en/privacy-policy/).\n\nAl enviar el cuestionario, das tu consentimiento.",
            "pt": "Podemos utilizar e partilhar os teus dados anonimizados para garantir a qualidade do nosso aconselhamento ou transmiti-los para fins científicos a terceiros qualificados e de confiança. Os dados anonimizados não permitem identificar-te. Encontras mais informações na nossa [política de privacidade](https://aids.ch/en/privacy-policy/).\n\nAo enviar o questionário, concordas com isto.",
        },
    },
}


def add_texts(apps, schema_editor):
    Text = apps.get_model("texts", "Text")
    for slug, text in TEXTS.items():
        Text.objects.get_or_create(
            slug=slug,
            defaults={
                "context": text["context"],
                "content": text["content"]["en"],
                "internal": text["internal"],
                **{
                    f"content_{lang}": content
                    for lang, content in text["content"].items()
                },
            },
        )


def remove_texts(apps, schema_editor):
    apps.get_model("texts", "Text").objects.filter(slug__in=TEXTS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("texts", "0004_client_step_errors"),
    ]

    operations = [
        migrations.RunPython(add_texts, remove_texts),
    ]
