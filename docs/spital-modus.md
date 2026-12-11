# Spital-Modus pro Standort (Location)

Der Spital-Modus ermöglicht es Spitälern (z. B. Inselspital), SURE ausschliesslich für Fragebogen, Datenerfassung und Beratung zu nutzen. Ab dem Schritt **Kommunikation** werden alle Klientinnen- und Klienten-Kanäle deaktiviert.

## Was der Spital-Modus bewirkt
- **Fragebogen & Tests bleiben identisch:** Ausfüllen durch Klientinnen/Klienten, Beratungsfragen, Testauswahl und Resultaterfassung funktionieren wie gewohnt.
- **Keine Klienten-Kommunikation:** Nach dem Speichern der Resultate wird der Fall direkt als **Geschlossen** markiert; der Tab **Kommunikation** entfällt. Es werden keine Resultat-Links, Verifizierungscodes oder Erinnerungen per SMS versendet, und es findet keine Telefonnummern-Verknüpfung statt (ein optionales Fragebogen-Link-SMS *vor* dem Ausfüllen bleibt unverändert).
- **Nur intern:** Fallnotizen und hochgeladene Dokumente sind automatisch intern und für Klientinnen/Klienten nie sichtbar.
- **Abschlusstext für Klientinnen/Klienten:** Der Text `client-done-hospital-message` (unter **Texts** im Admin) kann bei Bedarf den Platzhalter `{case_id}` enthalten, falls die Fallnummer auf der Abschlussseite angezeigt werden soll.
- **Datenschutzhinweis auf der Abschlussseite:** Auf der Abschlussseite (`ClientDoneView`) wird unterhalb der Abschlussmeldung die einklappbare Datenschutz-Box mit denselben Texten wie im normalen Ablauf angezeigt (`privacy-header`, `client-phone-privacy`, `client-phone-improving-health`).
- **Standortspezifische Hinweise auf der Abschlussseite:** Für jeden Standort (mit oder ohne Spital-Modus) können unter **Locations** im Feld **Instructions on final page** optionale, mehrsprachige Hinweise im Markdown-Format hinterlegt werden, die Klientinnen/Klienten auf der Abschlussseite angezeigt werden.

## Aktivieren / Deaktivieren (Admin)
1. Im Admin (`/admin/`) unter **Locations** den gewünschten Standort öffnen.
2. Die Checkbox **Hospital mode** aktivieren (bzw. deaktivieren) und auf **Save** klicken.
