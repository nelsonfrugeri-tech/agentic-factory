# Skills: seleção e padrão

## Princípio

Uma skill é um processo que termina em evidência, não um texto sobre boas práticas. Trazemos só o que
alguma etapa usa. O resto fica no `oh-my-harness`.

## Seleção

| Fase | Skill | Origem |
|---|---|---|
| Definir e planejar | `speckit-specify`, `-clarify`, `-plan`, `-tasks`, `-analyze` | spec-kit, com o template do usuário |
| Definir e planejar | `discovery`: conduz a ordem, a crítica dos especialistas e os gates | `discoverer` e `manage` |
| Planejar | `architecture` | `design` e `api-design` |
| Construir | `implement`, com limite de escopo | `implement` |
| Construir | `python` | `python` |
| Construir | `answer-review` | trecho de `developer` |
| Verificar | `test` | `test` |
| Verificar | `acceptance-testing`: testa o sistema como usuário e monta a evidência | **nova** |
| Verificar | `environment` | `environment` |
| Revisar | `review` | `review` e `reviewer` |
| Revisar | `security` | `security` |
| Entregar | `ci-cd` | `ci-cd` |
| Aprender | `retrospective`: compara previsto e realizado e propõe aprendizados | **nova** |
| Entregar | `release`: entrega local, volta atrás e relatório | **nova** |
| Apoio | `evidence`, `research`, `ai-systems` | `evidence`, `research` e `ai-engineer` |

Todas ficam disponíveis para todos. Cada agente já começa com até 5 carregadas. `typescript`,
`operate`, `observability`, `frontend-ui` e `kb-*` entram quando um repositório ou uma falha pedir.

## O que encontrei nas skills atuais

Auditoria por busca de texto em 15 skills: nenhuma tem seção de gotchas e nenhuma traz scripts. Os
limites de cada skill e a exigência de evidência são bons e devem ser mantidos.

## Padrão obrigatório

Ordem de escrita: critério de saída, desculpas, passos. Ordem no arquivo:

1. **Frontmatter:** `name` igual ao da pasta, até 64 caracteres, sem `claude` nem `anthropic`.
   `description` em terceira pessoa, até 1.024 caracteres: o que faz, quando usar e quando não usar.
   Só campos do padrão aberto Agent Skills, para valer em qualquer harness.
2. **Done means:** a evidência que uma pessoa confere no PR sem confiar no resumo do agente.
3. **Excuses and answers:** a desculpa e a resposta, com número e verbo.
4. **Steps:** passos numerados; cada um produz algo observável. Regra vaga vira medida.
5. **Gotchas:** só fatos que já causaram falha, com a origem. Vazio é aceitável; inventado, não.

Regras:

- Até 200 linhas, escolha nossa; o guia da Anthropic aceita 500. Detalhe vai para `references/`, um
  nível abaixo, com índice se passar de 100 linhas.
- Passo mecânico vira script em `scripts/`.
- A evidência vem de fora de quem gerou a mudança.
- Duas skills não disputam o mesmo gatilho.
- Regra que precisa valer sempre vira hook, teste ou permissão.
- Nada que o modelo já faça bem sem a skill.
- Sem modelo fixo: o plano decide. Sem nome, comando ou caminho de um projeto específico.

## Como cada skill é provada

Três cenários, escritos antes da skill e corrigidos por script, em sessão limpa:

1. Rodar sem a skill. Se os três já passam, a skill não é necessária.
2. Rodar com a skill. Sem melhora, ela sai.
3. Resultado duvidoso: repetir cada lado mais duas vezes.

É um teste de fumaça, não prova estatística. Com 16 skills nossas, são até 96 execuções na primeira
passada. O resultado fica em `evals/<skill>/`. Um teste à parte confere se cada pedido carrega a skill
certa.

## Gotchas

A seção começa vazia e recebe só falhas de agente já observadas. As falhas do motor viraram código e
teste, que valem mais do que texto.

## Como a biblioteca cresce

Ao fim de cada run, o agente propõe até 3 mudanças ligadas a uma falha daquele run. A pessoa aceita ou
recusa. Skill que não pega nada em um trimestre é arquivada.

## Fontes

*Agentic Engineering*, capítulos 3, 4 e 6; guia de skills da Anthropic; especificação Agent Skills.

## Pendências da `acceptance-testing`

Encontradas por leitura do código, a corrigir com teste na entrega 1:

- O validador não percebe uma tentativa gravada e omitida do relatório.
- O gravador aceita o SHA informado sem conferir com o repositório.
