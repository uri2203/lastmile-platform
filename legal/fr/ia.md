# Utilisation de l'intelligence artificielle dans Last-Mile

Version 3.0 · Mise à jour : 25 décembre 2026 · En vigueur dès sa publication

Documents associés : [Conditions](terminos.md) · [Accord de sous-traitance des données](encargo-datos.md) · [Avis aux chauffeurs](aviso-choferes.md) · [Annexe régionale](anexo-regional.md)

---

## 1. Fonctions qui utilisent l'IA ou l'automatisation

| Fonction | Fonctionnement | Qui décide |
|---|---|---|
| Suggestion de chauffeur | Calcule un score à partir de la proximité, de la charge de commandes, de l'évaluation et des zones habituelles du Chauffeur, avec les données de l'entreprise elle-même. Se contente de suggérer. | Une personne du Client effectue l'affectation. |
| Affectation automatique | Si un utilisateur d'administration ou d'exploitation du Client la demande, affecte la commande au Chauffeur ayant le meilleur score. | Le Client l'active et peut réaffecter à tout moment. |
| Délai estimé, demande et tarif suggéré | Règles et statistiques fondées sur l'historique des livraisons de l'entreprise. | Ce sont des estimations ; le Client décide de ce qu'il applique. |
| Assistant IA du tableau de bord | Répond aux questions de l'utilisateur. Envoie à un fournisseur d'IA (Groq, OpenAI ou Google, Annexe 3 de l'[Accord de sous-traitance des données](encargo-datos.md)) le texte saisi par l'utilisateur et les données de l'entreprise nécessaires pour répondre. | L'utilisateur. |

Chaque décision prise par ces fonctions est consignée dans un **journal de l'IA** que le Client peut consulter et exporter.

## 2. Transparence

- L'assistant se présente comme une IA ; ce n'est pas une personne.
- Les réponses de l'IA peuvent contenir des erreurs. Vérifiez les informations avant de les utiliser pour des décisions importantes, notamment fiscales ou relevant du droit du travail.
- Lorsque la loi l'exige (par exemple, l'art. 50 du règlement européen sur l'IA, la loi-cadre coréenne sur l'IA ou les règles d'étiquetage de la Chine), le contenu généré par l'IA sera identifié comme tel. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Décisions qui affectent des personnes

Les affectations automatiques et les évaluations peuvent affecter les Chauffeurs. C'est pourquoi :

1. Le Client définit et communique à ses Chauffeurs les règles d'affectation (au Mexique, la politique de gestion algorithmique de l'art. 291-J de la Ley Federal del Trabajo (loi fédérale du travail)).
2. Aucune décision qui limite, suspend ou met fin à l'accès d'un Chauffeur ne doit être prise par la seule machine : une personne du Client habilitée la réexamine (art. 291-P LFT ; art. 22 RGPD ; art. 20 LGPD ; directive (UE) 2024/2831).
3. Les fonctions n'utilisent ni ne déduisent de données relatives à la santé, aux émotions, aux conversations privées, à l'activité syndicale ou aux périodes en dehors du travail.

## 4. Données et fournisseurs d'IA

- Nous utilisons des offres payantes des fournisseurs d'IA dans lesquelles ceux-ci s'engagent à ne pas entraîner leurs modèles avec les données envoyées. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- Nous n'utilisons pas les données du Client pour entraîner des modèles, qu'ils nous soient propres ou appartiennent à des tiers.
- Le Client peut nous demander de ne pas utiliser l'assistant IA pour son compte. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Classification des risques (Union européenne)

Le règlement européen sur l'IA considère comme **à haut risque** les systèmes utilisés pour attribuer des tâches à des travailleurs sur la base de leur comportement ou de leurs caractéristiques, ou pour surveiller et évaluer leurs performances (annexe III, point 4). La suggestion et l'affectation automatique qui utilisent l'évaluation du Chauffeur peuvent relever de cette catégorie lorsqu'un Client dans l'UE les utilise avec des travailleurs. Les obligations applicables aux systèmes à haut risque s'appliquent à compter du **2 décembre 2027**. Avant cette date, Last-Mile satisfera aux exigences applicables aux fournisseurs ou, pour les Clients dans l'UE, cessera d'utiliser l'évaluation dans l'affectation automatique. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

Le Client dans l'UE qui utilise ces fonctions avec des travailleurs de plateformes applique en outre la directive (UE) 2024/2831 (information des travailleurs, supervision humaine, évaluation des risques).
