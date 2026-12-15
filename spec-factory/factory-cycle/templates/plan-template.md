# Plano técnico: [feature]

Status: [rascunho | aprovado] · Revisão [n] · [data] · Contrato: [spec.md](spec.md) · Time e acessos: [team-build.md](team-build.md)

## Como li a spec

[O resultado buscado, as suposições e o que ficou em dúvida.]

## Aprendizados usados

[O que veio do último relatório e da base de conhecimento, e o que mudou neste plano. "Nenhum" se for
o primeiro run.]

## Desenho e decisões

[Abordagem, arquivos envolvidos e alternativas descartadas, com o motivo. Se criou `research.md`, `data-model.md`,
`contracts/` ou `quickstart.md`, diga qual e por quê.]

## Fluxo e pontos críticos

[Diagrama curto das etapas deste trabalho.]

| Ponto | Por que é crítico | Como detectar | Parada |
|---|---|---|---|
| [ex.: altera regra de login] | [o que quebra e quão difícil é desfazer] | [caminho ou comando] | [antes de construir, review, uat ou nenhuma] |

Gates escolhidos no form: review_gate = [manual | auto] · uat_gate = [manual | auto]

Ponto crítico que aparecer depois e não estiver na tabela para na pessoa.

## Tarefas, modelos e estimativas

Gerada a partir do `team-build.md`. Tempo de trabalho de **agente**, não de pessoa. Esperado = (otimista + 4 × provável + pessimista) ÷ 6.

| Tarefa | Agente | Harness, modelo e esforço | Por que esta escolha | Otim. | Prov. | Pess. | Esperado |
|---|---|---|---|---|---|---|---|
| [T1] | [agentes] | [harness, modelo, esforço] | [motivo] | [min] | [min] | [min] | [min] |
| Total | - | - | - | [soma] | [soma] | [soma] | [esperado do total] |

Base da estimativa: [runs anteriores parecidos, com o número de casos | sem histórico]

## Limites

- Rodadas antes de parar: [n]
- Tempo de agente antes de parar: [n] min
- Os dois números são o `limits` do `team-build.md`. Sem `limits`, valem 5 rodadas e 510 min. O limite próprio
  pode ficar abaixo da soma dos pessimistas; diga o motivo em "Desenho e decisões".
- Espera pela pessoa: medida à parte, não conta no limite.

## Ambiente e verificação

Só vale o comando que a pessoa confirmar no form. `install`: no máximo 1. `test` e `check`: 0 ou mais, um comando por
linha. Comando entre crases, sem `|`, `&`, `;`, `>`, `<`, `$(` nem `&&`. Subir serviço não cabe aqui: o cenário que
precisa dele vira limite, com o motivo. Sem comando nenhum, escreva `Nenhum.` e apague a tabela.

| Uso | Comando | Precisa de |
|---|---|---|
| install | `[comando de instalar]` | [programas, separados por vírgula] |
| test | `[comando de testar]` | [programas] |
| check | `[comando de checar]` | [programas] |

## Riscos

| Risco | Resposta |
|---|---|
| [ ] | [ ] |

### Riscos assumidos

Só o risco que a pessoa decidiu aceitar contra evidência. Sem nenhum, escreva `Nenhum.` e apague a tabela.

| ID | Tipo | Decisão | Quem decidiu | Data | Evidência contra | O que pode acontecer | Como conferir |
|---|---|---|---|---|---|---|---|
| R-01 | [security, data_loss ou other] | [o que ficou decidido] | [quem] | [AAAA-MM-DD] | [código, teste, medição ou fonte] | [o efeito, se acontecer] | [comando ou cenário que mostra] |

## Segurança

Riscos de segurança deste trabalho e o cenário do `scenarios.json` que testa cada um. Todo cenário `security`
aparece aqui.

| Risco de segurança | Como se testa | Cenário |
|---|---|---|
| [ex.: dado de fora chega a um comando] | [o que o teste faz e o que deve acontecer] | [S-NN] |
