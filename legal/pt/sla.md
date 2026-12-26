# Acordo de Nível de Serviço (SLA) do Last-Mile

Versão 3.0 · Atualizado em: 25 de dezembro de 2026 · Em vigor a partir da publicação

Faz parte dos [Termos](terminos.md).

---

## 1. Disponibilidade

1.1. Comprometemo-nos com uma **disponibilidade mensal de 99,5 %** da API e do painel web. [[CONFIRMAR: exige plan de pago en Render; hoy render.yaml declara plan free, que se suspende por inactividad]]

1.2. Disponibilidade = minutos do mês em que a API responde corretamente ÷ minutos totais do mês, sem contar:
- manutenção programada avisada com pelo menos 72 horas de antecedência;
- força maior;
- falhas da conexão, dos telefones ou da configuração do Cliente;
- falhas de terceiros fora do nosso controle (SAT, PAC, processadores de pagamento, operadoras de telefonia e de mensagens, sinal de GPS), salvo se causadas por falha nossa;
- suspensões por falta de pagamento ou por descumprimento dos Termos.

## 2. Manutenção

- Programada: sábados das 02:00 às 06:00, horário do centro do México, com aviso de 72 horas por e-mail e no painel; máximo de 4 horas por evento.
- Emergencial: quando necessária para proteger o serviço ou os dados, com aviso assim que possível.

## 3. Suporte

E-mail: contacto@tuialista.com, de segunda a sexta, das 9:00 às 18:00 (horário do centro do México). Tempos máximos de **primeira resposta**:

| Severidade | Starter | Pro | Enterprise |
|---|---|---|---|
| Crítica: serviço fora do ar | 4 h | 2 h | 1 h |
| Alta: função principal afetada | 8 h | 4 h | 2 h |
| Média: função secundária afetada | 24 h | 12 h | 4 h |
| Baixa: consulta ou melhoria | 72 h | 48 h | 24 h |

As horas são contadas dentro do horário de suporte, exceto os incidentes críticos do plano Enterprise, que também são atendidos fora do horário. Chat na plataforma para Pro e Enterprise no horário de suporte; linha telefônica apenas para Enterprise quando o respectivo contrato a incluir. [[CONFIRMAR: estos tiempos con una sola persona operando; ajustarlos si no se pueden cumplir]]

## 4. Créditos

Se a disponibilidade mensal ficar abaixo de 99,5 %, o Cliente recebe um crédito sobre a mensalidade do mês afetado:

| Disponibilidade | Crédito |
|---|---|
| 99,0 % a < 99,5 % | 10 % |
| 95,0 % a < 99,0 % | 25 % |
| 90,0 % a < 95,0 % | 50 % |
| < 90,0 % | 100 % |

O crédito deve ser solicitado nos 30 dias seguintes ao mês afetado, escrevendo para contacto@tuialista.com, e é aplicado na fatura seguinte. Se o Cliente cancelar, é reembolsado. Os créditos são a compensação pelo descumprimento deste acordo, sem prejuízo dos direitos do Cliente por descumprimento grave (por exemplo, rescindir o contrato se a disponibilidade ficar abaixo de 95 % por dois meses consecutivos) nem da responsabilidade que a lei não permita limitar.

## 5. Relatórios

Publicaremos os incidentes relevantes e sua causa no painel ou por e-mail aos Clientes afetados.
