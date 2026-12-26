# Service-Level-Vereinbarung (SLA) von Last-Mile

Version 3.0 · Aktualisiert: 25. Dezember 2026 · Gültig ab Veröffentlichung

Bestandteil der [Bedingungen](terminos.md).

---

## 1. Verfügbarkeit

1.1. Wir verpflichten uns zu einer **monatlichen Verfügbarkeit von 99,5 %** der API und des Web-Dashboards. [[CONFIRMAR: exige plan de pago en Render; hoy render.yaml declara plan free, que se suspende por inactividad]]

1.2. Verfügbarkeit = Minuten des Monats, in denen die API korrekt antwortet ÷ Gesamtminuten des Monats, ohne Berücksichtigung von:
- geplanten Wartungsarbeiten, die mindestens 72 Stunden im Voraus angekündigt wurden;
- höherer Gewalt;
- Ausfällen der Verbindung, der Telefone oder der Konfiguration des Kunden;
- Ausfällen Dritter außerhalb unserer Kontrolle (SAT, PAC, Zahlungsdienstleister, Telefon- und Messaging-Anbieter, GPS-Signal), es sei denn, sie wurden durch unser Verschulden verursacht;
- Sperrungen wegen Nichtzahlung oder wegen Verstoßes gegen die Bedingungen.

## 2. Wartung

- Geplant: samstags von 02:00 bis 06:00 Uhr, Zeitzone Zentralmexiko, mit Ankündigung 72 Stunden im Voraus per E-Mail und im Dashboard; höchstens 4 Stunden je Wartungsfenster.
- Notfallwartung: wenn dies zum Schutz des Dienstes oder der Daten erforderlich ist, mit Benachrichtigung, sobald dies möglich ist.

## 3. Support

E-Mail: contacto@tuialista.com, montags bis freitags von 9:00 bis 18:00 Uhr (Zeitzone Zentralmexiko). Maximale Zeiten bis zur **ersten Antwort**:

| Schweregrad | Starter | Pro | Enterprise |
|---|---|---|---|
| Kritisch: Dienst ausgefallen | 4 Std. | 2 Std. | 1 Std. |
| Hoch: Hauptfunktion beeinträchtigt | 8 Std. | 4 Std. | 2 Std. |
| Mittel: Nebenfunktion beeinträchtigt | 24 Std. | 12 Std. | 4 Std. |
| Niedrig: Anfrage oder Verbesserungsvorschlag | 72 Std. | 48 Std. | 24 Std. |

Die Stunden zählen innerhalb der Supportzeiten, mit Ausnahme kritischer Störungen bei Enterprise, die auch außerhalb der Supportzeiten bearbeitet werden. Chat auf der Plattform für Pro und Enterprise während der Supportzeiten; Telefon-Hotline nur für Enterprise, sofern der Vertrag sie vorsieht. [[CONFIRMAR: estos tiempos con una sola persona operando; ajustarlos si no se pueden cumplir]]

## 4. Gutschriften

Sinkt die monatliche Verfügbarkeit unter 99,5 %, erhält der Kunde eine Gutschrift auf die Gebühr des betroffenen Monats:

| Verfügbarkeit | Gutschrift |
|---|---|
| 99,0 % bis < 99,5 % | 10 % |
| 95,0 % bis < 99,0 % | 25 % |
| 90,0 % bis < 95,0 % | 50 % |
| < 90,0 % | 100 % |

Die Gutschrift ist innerhalb von 30 Tagen nach dem betroffenen Monat per E-Mail an contacto@tuialista.com zu beantragen und wird auf der nächsten Rechnung verrechnet. Kündigt der Kunde, wird sie erstattet. Die Gutschriften sind der Ausgleich für die Nichteinhaltung dieser Vereinbarung, unbeschadet der Rechte des Kunden bei schwerwiegender Pflichtverletzung (zum Beispiel Kündigung des Vertrags, wenn die Verfügbarkeit in zwei aufeinanderfolgenden Monaten unter 95 % sinkt) und der gesetzlich nicht beschränkbaren Haftung.

## 5. Berichte

Wir veröffentlichen relevante Störungen und ihre Ursache im Dashboard oder per E-Mail an die betroffenen Kunden.
