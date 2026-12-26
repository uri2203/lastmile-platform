# Uso de Inteligencia Artificial en Last-Mile

Versión 3.0 · Actualizado: 25 de diciembre de 2026 · Vigente desde su publicación

Documentos relacionados: [Términos](terminos.md) · [Acuerdo de encargo de datos](encargo-datos.md) · [Aviso para choferes](aviso-choferes.md) · [Anexo regional](anexo-regional.md)

---

## 1. Qué funciones usan IA o automatización

| Función | Cómo funciona | Quién decide |
|---|---|---|
| Sugerencia de chofer | Calcula una puntuación con cercanía, carga de pedidos, calificación y zonas habituales del Chofer, con datos de la propia empresa. Solo sugiere. | Una persona del Cliente asigna. |
| Asignación automática | Si un usuario de administración u operación del Cliente la pide, asigna el pedido al Chofer con mejor puntuación. | El Cliente la activa y puede reasignar en cualquier momento. |
| Tiempo estimado, demanda y tarifa sugerida | Reglas y estadísticas sobre el historial de entregas de la empresa. | Son estimaciones; el Cliente decide qué aplica. |
| Asistente de IA del panel | Responde preguntas del usuario. Envía a un proveedor de IA (Groq, OpenAI o Google, Anexo 3 del [Acuerdo de encargo de datos](encargo-datos.md)) el texto que el usuario escribe y los datos de la empresa necesarios para responder. | El usuario. |

Cada decisión de estas funciones queda en una **bitácora de IA** que el Cliente puede consultar y exportar.

## 2. Transparencia

- El asistente se identifica como IA; no es una persona.
- Las respuestas de la IA pueden contener errores. Verifique la información antes de usarla para decisiones importantes, en especial fiscales o laborales.
- Cuando la ley lo exija (por ejemplo, el art. 50 del Reglamento europeo de IA, la Ley Básica de IA de Corea o las normas de etiquetado de China), el contenido generado por IA se identificará como tal. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Decisiones que afectan a personas

Las asignaciones automáticas y las calificaciones pueden afectar a los Choferes. Por eso:

1. El Cliente define y comunica a sus Choferes las reglas de asignación (en México, la política de gestión algorítmica del art. 291-J de la Ley Federal del Trabajo).
2. Ninguna decisión que limite, suspenda o termine el acceso de un Chofer debe tomarse solo por la máquina: una persona del Cliente con autoridad la revisa (art. 291-P LFT; art. 22 RGPD; art. 20 LGPD; Directiva (UE) 2024/2831).
3. Las funciones no usan ni infieren datos de salud, emociones, conversaciones privadas, actividad sindical ni de periodos fuera del trabajo.

## 4. Datos y proveedores de IA

- Usamos planes de pago de los proveedores de IA en los que estos se comprometen a no entrenar sus modelos con los datos enviados. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- No usamos los datos del Cliente para entrenar modelos propios ni de terceros.
- El Cliente puede pedirnos no usar el asistente de IA para su cuenta. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Clasificación de riesgo (Unión Europea)

El Reglamento europeo de IA considera de **alto riesgo** los sistemas usados para asignar tareas a trabajadores según su comportamiento o sus rasgos, o para supervisar y evaluar su desempeño (Anexo III, punto 4). La sugerencia y la asignación automática que usan la calificación del Chofer pueden entrar en esa categoría cuando un Cliente en la UE las usa con trabajadores. Las obligaciones de los sistemas de alto riesgo se aplican desde el **2 de diciembre de 2027**. Antes de esa fecha, Last-Mile completará los requisitos de proveedor o, para Clientes en la UE, dejará de usar la calificación en la asignación automática. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

El Cliente en la UE que use estas funciones con trabajadores de plataformas aplica además la Directiva (UE) 2024/2831 (información a trabajadores, supervisión humana, evaluación de riesgos).
