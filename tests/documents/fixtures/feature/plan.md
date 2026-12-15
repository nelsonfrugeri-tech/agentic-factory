# Plano técnico: 003-listar-itens

Status: rascunho · Revisão 1 · 2026-12-12 · Contrato: [spec.md](spec.md) · Time e acessos: [team-build.md](team-build.md)

## Como li a spec

O resultado buscado é ler os itens guardados. Suponho que o arquivo de dados é texto com um item por linha.

## Aprendizados usados

Nenhum. É o primeiro run.

## Desenho e decisões

Um comando novo, `ver`, em `src/lista/cli.py`, que lê `dados/itens.txt`. Descartei um banco de dados: o arquivo de
texto já existe e basta.

## Fluxo e pontos críticos

```text
T1 comando ver → T2 teste de segurança → merge
```

| Ponto | Por que é crítico | Como detectar | Parada |
|---|---|---|---|
| Nome de arquivo com `..` | o comando leria fora da pasta de dados | cenário S-02 | review |

Gates escolhidos no form: review_gate = auto · uat_gate = manual

Ponto crítico que aparecer depois e não estiver na tabela para na pessoa.

## Tarefas, modelos e estimativas

Gerada a partir do `team-build.md`. Tempo de trabalho de **agente**, não de pessoa. Esperado = (otimista + 4 × provável + pessimista) ÷ 6.

| Tarefa | Agente | Harness, modelo e esforço | Por que esta escolha | Otim. | Prov. | Pess. | Esperado |
|---|---|---|---|---|---|---|---|
| T1 | software-engineer | claude-code, sonnet, high | mudança pequena e testável | 5 | 15 | 40 | 18 |
| T2 | software-engineer | claude-code, sonnet, high | cenário de segurança | 5 | 10 | 20 | 11 |
| Total | - | - | - | 10 | 25 | 60 | 28 |

Base da estimativa: sem histórico

## Limites

- Rodadas antes de parar: 5
- Tempo de agente antes de parar: 510 min
- Os dois números são o `limits` do `team-build.md`.
- Espera pelo GitHub e pela pessoa: medida à parte, não conta no limite.

## Ambiente e verificação

| Uso | Comando | Precisa de |
|---|---|---|
| test | `python3 bin/lista ver` | — |

## Riscos

| Risco | Resposta |
|---|---|
| O arquivo de dados não existe | o comando diz que não há itens e sai com 0 |

### Riscos assumidos

Nenhum.

## Segurança

| Risco de segurança | Como se testa | Cenário |
|---|---|---|
| Caminho com `..` sai da pasta de dados | pedir `lista ver ../segredo` e esperar recusa | S-02 |
