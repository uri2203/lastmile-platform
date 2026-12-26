# Uso de Inteligência Artificial no Last-Mile

Versão 3.0 · Atualizado em: 25 de dezembro de 2026 · Em vigor a partir da publicação

Documentos relacionados: [Termos](terminos.md) · [Acordo de tratamento de dados](encargo-datos.md) · [Aviso para motoristas](aviso-choferes.md) · [Anexo regional](anexo-regional.md)

---

## 1. Quais funções usam IA ou automação

| Função | Como funciona | Quem decide |
|---|---|---|
| Sugestão de motorista | Calcula uma pontuação com proximidade, carga de pedidos, avaliação e zonas habituais do Motorista, com dados da própria empresa. Apenas sugere. | Uma pessoa do Cliente faz a atribuição. |
| Atribuição automática | Se um usuário de administração ou operação do Cliente solicitar, atribui o pedido ao Motorista com a melhor pontuação. | O Cliente a ativa e pode reatribuir a qualquer momento. |
| Tempo estimado, demanda e tarifa sugerida | Regras e estatísticas sobre o histórico de entregas da empresa. | São estimativas; o Cliente decide o que aplica. |
| Assistente de IA do painel | Responde a perguntas do usuário. Envia a um fornecedor de IA (Groq, OpenAI ou Google, Anexo 3 do [Acordo de tratamento de dados](encargo-datos.md)) o texto que o usuário escreve e os dados da empresa necessários para responder. | O usuário. |

Cada decisão dessas funções fica registrada em um **log de IA** que o Cliente pode consultar e exportar.

## 2. Transparência

- O assistente se identifica como IA; não é uma pessoa.
- As respostas da IA podem conter erros. Verifique as informações antes de usá-las para decisões importantes, em especial fiscais ou trabalhistas.
- Quando a lei exigir (por exemplo, o art. 50 do Regulamento europeu da IA, a Lei Básica de IA da Coreia ou as normas de rotulagem da China), o conteúdo gerado por IA será identificado como tal. [[CONFIRMAR: marcar como "Generado con IA" las respuestas del asistente; ver arreglos-de-codigo.md]]

## 3. Decisões que afetam pessoas

As atribuições automáticas e as avaliações podem afetar os Motoristas. Por isso:

1. O Cliente define e comunica aos seus Motoristas as regras de atribuição (no México, a política de gestão algorítmica do art. 291-J da Ley Federal del Trabajo).
2. Nenhuma decisão que limite, suspenda ou encerre o acesso de um Motorista deve ser tomada apenas pela máquina: uma pessoa do Cliente com autoridade a revisa (art. 291-P LFT; art. 22 RGPD; art. 20 LGPD; Diretiva (UE) 2024/2831).
3. As funções não usam nem inferem dados de saúde, emoções, conversas privadas, atividade sindical nem de períodos fora do trabalho.

## 4. Dados e fornecedores de IA

- Usamos planos pagos dos fornecedores de IA nos quais eles se comprometem a não treinar seus modelos com os dados enviados. [[CONFIRMAR: llaves de pago activas y sin entrenamiento; con Gemini gratuito Google puede usar y revisar los datos]]
- Não usamos os dados do Cliente para treinar modelos próprios ou de terceiros.
- O Cliente pode nos pedir que não usemos o assistente de IA em sua conta. [[CONFIRMAR: interruptor por empresa para apagar el asistente; ver arreglos-de-codigo.md]]

## 5. Classificação de risco (União Europeia)

O Regulamento europeu da IA considera de **risco elevado** os sistemas usados para atribuir tarefas a trabalhadores com base em seu comportamento ou em suas características, ou para monitorar e avaliar seu desempenho (Anexo III, ponto 4). A sugestão e a atribuição automática que usam a avaliação do Motorista podem se enquadrar nessa categoria quando um Cliente na UE as utiliza com trabalhadores. As obrigações dos sistemas de risco elevado aplicam-se a partir de **2 de dezembro de 2027**. Antes dessa data, o Last-Mile cumprirá os requisitos de fornecedor ou, para Clientes na UE, deixará de usar a avaliação na atribuição automática. [[CONFIRMAR: qué ruta elegir; ver arreglos-de-codigo.md]]

O Cliente na UE que use essas funções com trabalhadores de plataformas aplica também a Diretiva (UE) 2024/2831 (informação aos trabalhadores, supervisão humana, avaliação de riscos).
