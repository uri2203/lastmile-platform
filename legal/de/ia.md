# Einsatz künstlicher Intelligenz in Last-Mile

Version 3.0 · Aktualisiert: 25. Dezember 2026 · Gültig ab Veröffentlichung

Zugehörige Dokumente: [Bedingungen](terminos.md) · [Auftragsverarbeitungsvertrag](encargo-datos.md) · [Datenschutzhinweise für Fahrer](aviso-choferes.md) · [Regionaler Anhang](anexo-regional.md)

---

## 1. Welche Funktionen KI oder Automatisierung nutzen

| Funktion | Funktionsweise | Wer entscheidet |
|---|---|---|
| Fahrervorschlag | Berechnet einen Punktwert aus Nähe, Auftragslast, Bewertung und üblichen Gebieten des Fahrers, mit Daten des Unternehmens selbst. Macht nur Vorschläge. | Eine Person des Kunden nimmt die Zuweisung vor. |
| Automatische Zuweisung | Fordert ein Nutzer aus Verwaltung oder Betrieb des Kunden sie an, wird der Auftrag dem Fahrer mit dem besten Punktwert zugewiesen. | Der Kunde aktiviert sie und kann jederzeit neu zuweisen. |
| Voraussichtliche Zeit, Nachfrage und vorgeschlagener Tarif | Regeln und Statistiken auf Grundlage der Zustellhistorie des Unternehmens. | Es handelt sich um Schätzungen; der Kunde entscheidet, was er anwendet. |
| KI-Assistent im Dashboard | Beantwortet Fragen des Nutzers. Übermittelt an einen KI-Anbieter (Groq, OpenAI oder Google, Anlage 3 des [Auftragsverarbeitungsvertrags](encargo-datos.md)) den vom Nutzer eingegebenen Text und die zur Beantwortung erforderlichen Unternehmensdaten. | Der Nutzer. |

Jede Entscheidung dieser Funktionen wird in einem **KI-Protokoll** festgehalten, das der Kunde einsehen und exportieren kann.

## 2. Transparenz

- Der Assistent gibt sich als KI zu erkennen; er ist kein Mensch.
- Die Antworten der KI können Fehler enthalten. Prüfen Sie die Informationen, bevor Sie sie für wichtige Entscheidungen verwenden, insbesondere steuer- oder arbeitsrechtliche.
- Soweit gesetzlich vorgeschrieben (zum Beispiel Art. 50 der europäischen KI-Verordnung, das koreanische KI-Rahmengesetz oder die chinesischen Kennzeichnungsvorschriften), werden KI-generierte Inhalte als solche gekennzeichnet. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Entscheidungen, die Personen betreffen

Automatische Zuweisungen und Bewertungen können sich auf die Fahrer auswirken. Deshalb gilt:

1. Der Kunde legt die Zuweisungsregeln fest und teilt sie seinen Fahrern mit (in Mexiko die Richtlinie zum algorithmischen Management nach Art. 291-J der Ley Federal del Trabajo (Bundesarbeitsgesetz)).
2. Keine Entscheidung, die den Zugang eines Fahrers einschränkt, aussetzt oder beendet, darf allein von der Maschine getroffen werden: Eine befugte Person des Kunden überprüft sie (Art. 291-P LFT; Art. 22 DSGVO; Art. 20 LGPD; Richtlinie (EU) 2024/2831).
3. Die Funktionen verwenden keine Daten über Gesundheit, Emotionen, private Gespräche, gewerkschaftliche Betätigung oder Zeiten außerhalb der Arbeit und ziehen keine entsprechenden Rückschlüsse.

## 4. Daten und KI-Anbieter

- Wir nutzen kostenpflichtige Tarife der KI-Anbieter, in denen sich diese verpflichten, ihre Modelle nicht mit den übermittelten Daten zu trainieren. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- Wir verwenden die Daten des Kunden nicht zum Training eigener oder fremder Modelle.
- Der Kunde kann verlangen, dass der KI-Assistent für sein Konto nicht genutzt wird. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Risikoeinstufung (Europäische Union)

Die europäische KI-Verordnung stuft Systeme als **Hochrisiko** ein, die verwendet werden, um Beschäftigten Aufgaben auf der Grundlage ihres Verhaltens oder ihrer Eigenschaften zuzuweisen oder ihre Leistung zu überwachen und zu bewerten (Anhang III Nummer 4). Der Vorschlag und die automatische Zuweisung, die die Bewertung des Fahrers verwenden, können in diese Kategorie fallen, wenn ein Kunde in der EU sie bei Beschäftigten einsetzt. Die Pflichten für Hochrisiko-Systeme gelten ab dem **2. Dezember 2027**. Vor diesem Datum wird Last-Mile die Anforderungen an Anbieter erfüllen oder, für Kunden in der EU, die Bewertung nicht mehr für die automatische Zuweisung verwenden. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

Ein Kunde in der EU, der diese Funktionen bei Plattformbeschäftigten einsetzt, wendet zusätzlich die Richtlinie (EU) 2024/2831 an (Information der Beschäftigten, menschliche Aufsicht, Risikobewertung).
