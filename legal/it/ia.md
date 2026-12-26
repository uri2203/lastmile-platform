# Uso dell'Intelligenza Artificiale in Last-Mile

Versione 3.0 · Aggiornato al: 25 dicembre 2026 · In vigore dalla pubblicazione

Documenti correlati: [Termini](terminos.md) · [Accordo sul trattamento dei dati](encargo-datos.md) · [Informativa per gli autisti](aviso-choferes.md) · [Allegato regionale](anexo-regional.md)

---

## 1. Quali funzioni utilizzano IA o automazione

| Funzione | Come funziona | Chi decide |
|---|---|---|
| Suggerimento dell'autista | Calcola un punteggio in base a vicinanza, carico di ordini, valutazione e zone abituali dell'Autista, con dati dell'impresa stessa. Si limita a suggerire. | Una persona del Cliente effettua l'assegnazione. |
| Assegnazione automatica | Se un utente di amministrazione od operazioni del Cliente la richiede, assegna l'ordine all'Autista con il punteggio migliore. | Il Cliente la attiva e può riassegnare in qualsiasi momento. |
| Tempo stimato, domanda e tariffa suggerita | Regole e statistiche sullo storico delle consegne dell'impresa. | Sono stime; il Cliente decide che cosa applicare. |
| Assistente IA del pannello | Risponde alle domande dell'utente. Invia a un fornitore di IA (Groq, OpenAI o Google, Allegato 3 dell'[Accordo sul trattamento dei dati](encargo-datos.md)) il testo scritto dall'utente e i dati dell'impresa necessari per rispondere. | L'utente. |

Ogni decisione di queste funzioni viene annotata in un **registro IA** che il Cliente può consultare ed esportare.

## 2. Trasparenza

- L'assistente si identifica come IA; non è una persona.
- Le risposte dell'IA possono contenere errori. Verifichi le informazioni prima di utilizzarle per decisioni importanti, in particolare fiscali o lavoristiche.
- Quando la legge lo richiede (ad esempio, l'art. 50 del Regolamento europeo sull'IA, la Legge quadro sull'IA della Corea o le norme cinesi sull'etichettatura), i contenuti generati dall'IA saranno identificati come tali. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Decisioni che incidono sulle persone

Le assegnazioni automatiche e le valutazioni possono incidere sugli Autisti. Pertanto:

1. Il Cliente definisce e comunica ai propri Autisti le regole di assegnazione (in Messico, la politica di gestione algoritmica dell'art. 291-J della Ley Federal del Trabajo).
2. Nessuna decisione che limiti, sospenda o interrompa l'accesso di un Autista deve essere presa solo dalla macchina: una persona del Cliente dotata dei poteri necessari la riesamina (art. 291-P LFT; art. 22 GDPR; art. 20 LGPD; Direttiva (UE) 2024/2831).
3. Le funzioni non utilizzano né deducono dati sulla salute, emozioni, conversazioni private, attività sindacale né su periodi al di fuori del lavoro.

## 4. Dati e fornitori di IA

- Utilizziamo piani a pagamento dei fornitori di IA nei quali questi si impegnano a non addestrare i propri modelli con i dati inviati. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- Non utilizziamo i dati del Cliente per addestrare modelli propri o di terzi.
- Il Cliente può chiederci di non utilizzare l'assistente IA per il proprio account. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Classificazione del rischio (Unione europea)

Il Regolamento europeo sull'IA considera **ad alto rischio** i sistemi utilizzati per assegnare compiti ai lavoratori sulla base del loro comportamento o delle loro caratteristiche, o per monitorarne e valutarne le prestazioni (Allegato III, punto 4). Il suggerimento e l'assegnazione automatica che utilizzano la valutazione dell'Autista possono rientrare in tale categoria quando un Cliente nell'UE li utilizza con lavoratori. Gli obblighi relativi ai sistemi ad alto rischio si applicano dal **2 dicembre 2027**. Prima di tale data, Last-Mile completerà i requisiti previsti per il fornitore oppure, per i Clienti nell'UE, smetterà di utilizzare la valutazione nell'assegnazione automatica. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

Il Cliente nell'UE che utilizza queste funzioni con lavoratori delle piattaforme applica inoltre la Direttiva (UE) 2024/2831 (informazioni ai lavoratori, supervisione umana, valutazione dei rischi).
