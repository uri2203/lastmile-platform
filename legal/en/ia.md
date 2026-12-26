# Use of Artificial Intelligence in Last-Mile

Version 3.0 · Updated: December 25, 2026 · Effective upon publication

Related documents: [Terms](terminos.md) · [Data Processing Agreement](encargo-datos.md) · [Notice for Drivers](aviso-choferes.md) · [Regional Annex](anexo-regional.md)

---

## 1. Which features use AI or automation

| Feature | How it works | Who decides |
|---|---|---|
| Driver suggestion | Calculates a score based on the Driver's proximity, order load, rating and usual zones, using the business's own data. It only suggests. | A person at the Customer makes the assignment. |
| Automatic assignment | If an administration or operations user of the Customer requests it, assigns the order to the Driver with the best score. | The Customer turns it on and can reassign at any time. |
| Estimated time, demand and suggested rate | Rules and statistics based on the business's delivery history. | These are estimates; the Customer decides what to apply. |
| Dashboard AI assistant | Answers the user's questions. Sends to an AI provider (Groq, OpenAI or Google, Annex 3 of the [Data Processing Agreement](encargo-datos.md)) the text the user types and the business data needed to answer. | The user. |

Every decision made by these features is recorded in an **AI log** that the Customer can consult and export.

## 2. Transparency

- The assistant identifies itself as AI; it is not a person.
- AI answers may contain errors. Verify the information before using it for important decisions, especially tax or employment decisions.
- Where the law requires (for example, Article 50 of the EU AI Act, Korea's AI Basic Act or China's labeling rules), AI-generated content will be identified as such. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Decisions that affect people

Automatic assignments and ratings may affect Drivers. Therefore:

1. The Customer defines the assignment rules and communicates them to its Drivers (in Mexico, the algorithmic management policy under Article 291-J of the Ley Federal del Trabajo (Federal Labor Law)).
2. No decision that restricts, suspends or terminates a Driver's access should be taken by the machine alone: a person at the Customer with authority reviews it (Art. 291-P LFT; Art. 22 GDPR; Art. 20 LGPD; Directive (EU) 2024/2831).
3. The features do not use or infer data on health, emotions, private conversations, trade union activity or periods outside work.

## 4. Data and AI providers

- We use paid plans from AI providers under which they undertake not to train their models on the data sent. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- We do not use Customer data to train our own or third-party models.
- The Customer may ask us not to use the AI assistant for its account. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Risk classification (European Union)

The EU AI Act classifies as **high-risk** systems used to allocate tasks to workers based on their behavior or personal traits, or to monitor and evaluate their performance (Annex III, point 4). Driver suggestion and automatic assignment that use the Driver's rating may fall into that category when a Customer in the EU uses them with workers. The obligations for high-risk systems apply from **December 2, 2027**. Before that date, Last-Mile will complete the provider requirements or, for Customers in the EU, will stop using the rating in automatic assignment. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

A Customer in the EU that uses these features with platform workers is also subject to Directive (EU) 2024/2831 (information to workers, human oversight, risk assessment).
