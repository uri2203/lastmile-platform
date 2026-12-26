# Gebruik van Kunstmatige Intelligentie in Last-Mile

Versie 3.0 · Bijgewerkt: 25 december 2026 · Van kracht vanaf publicatie

Gerelateerde documenten: [Voorwaarden](terminos.md) · [Verwerkersovereenkomst](encargo-datos.md) · [Kennisgeving voor chauffeurs](aviso-choferes.md) · [Regionale bijlage](anexo-regional.md)

---

## 1. Welke functies AI of automatisering gebruiken

| Functie | Hoe het werkt | Wie beslist |
|---|---|---|
| Chauffeurssuggestie | Berekent een score op basis van nabijheid, aantal bestellingen, beoordeling en gebruikelijke zones van de Chauffeur, met gegevens van de onderneming zelf. Doet alleen een suggestie. | Een persoon bij de Klant wijst toe. |
| Automatische toewijzing | Als een gebruiker van de administratie of operatie van de Klant erom vraagt, wijst zij de bestelling toe aan de Chauffeur met de beste score. | De Klant schakelt haar in en kan op elk moment opnieuw toewijzen. |
| Geschatte tijd, vraag en voorgesteld tarief | Regels en statistieken op basis van de leveringsgeschiedenis van de onderneming. | Het zijn schattingen; de Klant beslist wat hij toepast. |
| AI-assistent in het dashboard | Beantwoordt vragen van de gebruiker. Stuurt naar een AI-aanbieder (Groq, OpenAI of Google, Bijlage 3 van de [Verwerkersovereenkomst](encargo-datos.md)) de tekst die de gebruiker typt en de gegevens van de onderneming die nodig zijn om te antwoorden. | De gebruiker. |

Elk besluit van deze functies wordt vastgelegd in een **AI-logboek** dat de Klant kan raadplegen en exporteren.

## 2. Transparantie

- De assistent maakt zich bekend als AI; het is geen persoon.
- De antwoorden van de AI kunnen fouten bevatten. Controleer de informatie voordat u die gebruikt voor belangrijke beslissingen, in het bijzonder fiscale of arbeidsrechtelijke.
- Waar de wet dat vereist (bijvoorbeeld artikel 50 van de Europese AI-verordening, de Koreaanse AI-basiswet of de Chinese etiketteringsregels), wordt door AI gegenereerde inhoud als zodanig aangeduid. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Besluiten die personen raken

Automatische toewijzingen en beoordelingen kunnen gevolgen hebben voor de Chauffeurs. Daarom:

1. Bepaalt de Klant de toewijzingsregels en deelt hij die mee aan zijn Chauffeurs (in Mexico het beleid inzake algoritmisch management van art. 291-J van de Ley Federal del Trabajo (Federale Arbeidswet)).
2. Mag geen besluit dat de toegang van een Chauffeur beperkt, opschort of beëindigt uitsluitend door de machine worden genomen: een bevoegde persoon bij de Klant beoordeelt het (art. 291-P LFT; art. 22 AVG; art. 20 LGPD; Richtlijn (EU) 2024/2831).
3. Gebruiken of herleiden de functies geen gegevens over gezondheid, emoties, privégesprekken, vakbondsactiviteiten of perioden buiten het werk.

## 4. Gegevens en AI-aanbieders

- Wij gebruiken betaalde abonnementen van AI-aanbieders waarin deze zich ertoe verbinden hun modellen niet te trainen met de verzonden gegevens. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- Wij gebruiken de gegevens van de Klant niet om eigen modellen of modellen van derden te trainen.
- De Klant kan ons vragen de AI-assistent voor zijn account niet te gebruiken. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Risicoclassificatie (Europese Unie)

De Europese AI-verordening beschouwt systemen die worden gebruikt om taken toe te wijzen aan werknemers op basis van hun gedrag of persoonlijke kenmerken, of om hun prestaties te monitoren en te evalueren, als systemen met een **hoog risico** (Bijlage III, punt 4). De chauffeurssuggestie en de automatische toewijzing die de beoordeling van de Chauffeur gebruiken, kunnen in die categorie vallen wanneer een Klant in de EU ze met werknemers gebruikt. De verplichtingen voor systemen met een hoog risico gelden vanaf **2 december 2027**. Vóór die datum zal Last-Mile aan de vereisten voor aanbieders voldoen of, voor Klanten in de EU, de beoordeling niet langer gebruiken bij de automatische toewijzing. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

Op een Klant in de EU die deze functies gebruikt met platformwerkers is daarnaast Richtlijn (EU) 2024/2831 van toepassing (informatie aan werknemers, menselijk toezicht, risicobeoordeling).
