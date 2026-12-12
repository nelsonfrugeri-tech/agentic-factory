# Plano técnico: [feature]

Status: [rascunho | aprovado] · Revisão [n] · [data] · Contrato: [spec.md](spec.md) · Time e acessos: [team-build.md](team-build.md)

## Como li a spec

[O resultado buscado, as suposições e o que ficou em dúvida.]

## Aprendizados usados

[O que veio do último relatório e da base de conhecimento, e o que mudou neste plano. "Nenhum" se for
o primeiro run.]

## Desenho e decisões

[Abordagem, arquivos envolvidos e alternativas descartadas, com o motivo.]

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
- Espera pelo GitHub e pela pessoa: medida à parte, não conta no limite.

## Ambiente e verificação

[Como instalar, subir, verificar, testar, derrubar e voltar atrás. Vem do `factory.yml` do projeto.]

## Riscos

| Risco | Resposta |
|---|---|
| [ ] | [ ] |

## Segurança

Riscos de segurança deste trabalho e o cenário do `scenarios.json` que testa cada um. Todo cenário `security`
aparece aqui.

| Risco de segurança | Como se testa | Cenário |
|---|---|---|
| [ex.: dado de fora chega a um comando] | [o que o teste faz e o que deve acontecer] | [S-NN] |
