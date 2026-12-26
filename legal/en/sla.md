# Last-Mile Service Level Agreement (SLA)

Version 3.0 · Updated: December 25, 2026 · Effective upon publication

Forms part of the [Terms](terminos.md).

---

## 1. Availability

1.1. We commit to **monthly availability of 99.5%** for the API and the web dashboard. [[CONFIRMAR: exige plan de pago en Render; hoy render.yaml declara plan free, que se suspende por inactividad]]

1.2. Availability = minutes in the month during which the API responds correctly ÷ total minutes in the month, excluding:
- scheduled maintenance announced at least 72 hours in advance;
- force majeure;
- failures of the Customer's connection, phones or configuration;
- failures of third parties beyond our control (SAT, PAC, payment processors, telephone and messaging carriers, GPS signal), unless our fault causes them;
- suspensions for non-payment or breach of the Terms.

## 2. Maintenance

- Scheduled: Saturdays from 02:00 to 06:00, Central Mexico time, with 72 hours' notice by email and in the dashboard; maximum 4 hours per event.
- Emergency: when necessary to protect the service or the data, with notice as soon as possible.

## 3. Support

Email: contacto@tuialista.com, Monday to Friday from 9:00 to 18:00 (Central Mexico time). Maximum **first response** times:

| Severity | Starter | Pro | Enterprise |
|---|---|---|---|
| Critical: service down | 4 h | 2 h | 1 h |
| High: main feature affected | 8 h | 4 h | 2 h |
| Medium: secondary feature affected | 24 h | 12 h | 4 h |
| Low: inquiry or enhancement | 72 h | 48 h | 24 h |

Hours are counted within support hours, except for Enterprise critical incidents, which are also handled outside support hours. In-platform chat for Pro and Enterprise during support hours; telephone line only for Enterprise where its contract includes it. [[CONFIRMAR: estos tiempos con una sola persona operando; ajustarlos si no se pueden cumplir]]

## 4. Service credits

If monthly availability falls below 99.5%, the Customer receives a credit on the fee for the affected month:

| Availability | Credit |
|---|---|
| 99.0% to < 99.5% | 10% |
| 95.0% to < 99.0% | 25% |
| 90.0% to < 95.0% | 50% |
| < 90.0% | 100% |

Credits must be requested within 30 days after the affected month by writing to contacto@tuialista.com and are applied to the next invoice. If the Customer cancels, the credit is refunded. Credits are the compensation for failing to meet this agreement, without prejudice to the Customer's rights in the event of a serious breach (for example, terminating the contract if availability falls below 95% for two consecutive months) or to liability that the law does not allow to be limited.

## 5. Reports

We will publish relevant incidents and their cause in the dashboard or by email to the affected Customers.
