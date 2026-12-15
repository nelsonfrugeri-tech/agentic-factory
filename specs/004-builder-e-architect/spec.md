Status: Approved
Owner: @nelsonfrugeri-tech
Last updated: 2026-12-14
Parent: [001-agentic-factory](../001-agentic-factory/spec.md)

### Goal

Permitir que uma pessoa comece ou continue qualquer projeto Git local, em qualquer linguagem, só conversando. O
`builder-factory` conduz a factory. O `architect-factory` entende o objetivo e constrói a spec antes do código. O
resultado é observado quando uma pasta vazia e um projeto Go existente chegam, cada um, a uma feature pronta em uma
branch, sem GitHub e sem arquivo da factory fora do padrão do spec-kit.

### Pacotes

| Pacote | O que tem | Onde fica |
|---|---|---|
| `builder-factory` | servidor MCP, motor e instalador | Mac |
| `team-factory` | personas, skills e especialistas | Mac |
| `spec-factory` | spec-kit oficial com o nosso preset | projeto |

`agentic-factory` continua sendo o nome do produto, da pasta raiz e do plugin.

### Personas

O sufixo `-factory` marca quem tem um papel no time. Skills e especialistas ficam sem sufixo: `architect`,
`software-engineer`, `ai-engineer`, `sre` e `tech-manager`.

| Persona | Papel | Fala com a pessoa |
|---|---|---|
| `builder-factory` | instala, inicia projetos, acompanha e entrega | sim |
| `architect-factory` | lidera o projeto e guarda a spec; substitui o `discoverer` | sim |
| `developer-factory`, `reviewer-factory`, `tester-factory`, `security-factory`, `advisor-factory` | constroem e verificam | só pelos dois acima, ou quando a pessoa abre a conversa deles no Orca |

**`builder-factory`: prático, calmo e breve.**

| Modo | Entra quando | Entrega |
|---|---|---|
| Setup | instalar, atualizar ou consertar | máquina conferida |
| Kickoff | começar em um projeto | `spec-factory` no projeto e etapa identificada |
| Build | o plano foi aprovado | andamento, custo e decisões pendentes |
| Delivery | o trabalho terminou | o que foi feito, provado e não provado |

**`architect-factory`: curioso, crítico e construtivo.**

| Modo | Entra quando | Entrega |
|---|---|---|
| Study | o projeto existe e ainda não foi estudado | mapa, padrões em uso e riscos, com arquivo e linha |
| Research | há ideia, mas não há requisitos | opções com fontes e uma recomendação |
| Refinement | há material, ou a pesquisa terminou | objetivo, escopo e dúvidas resolvidas |
| Spec | o escopo está claro | constitution, spec, plano e tarefas |
| Guardian | algo foge da spec na construção | ajuste na spec ou recusa, com o motivo |

### Acceptance criteria

**Conversa e etapas**

- [ ] B-01: o MCP diz a etapa do projeto por fatos que ele mesmo confere. Sem constitution aprovada, é `onboarding`;
  com ela, `development`. O modelo não escolhe a etapa.
- [ ] B-02: em `onboarding`, projeto novo recebe ajuda para escrever a constitution. Projeto existente passa antes
  pelo modo Study, e a constitution parte do que já é verdade no código.
- [ ] B-03: em `development`, a conversa descobre se há material de requisitos. Com material, vai para Refinement; sem
  material, para Research.
- [ ] B-04: o modo atual é sempre dito à pessoa, e ela pode pedir outro.
- [ ] B-05: mudança pequena segue um caminho curto, com uma spec de poucas linhas. Ela continua exigindo aprovação,
  testes e segurança.

**Architect**

- [ ] B-06: nenhuma spec é escrita sem um objetivo, em uma frase, confirmado pela pessoa. O MCP guarda o objetivo, o
  devolve a cada passo e o coloca na instrução de todo agente que a factory abre.
- [ ] B-07: toda discordância traz evidência: código, teste, medição ou fonte. Sem evidência, é dita como hipótese.
- [ ] B-08: a pessoa decide. O architect não repete o argumento sem evidência nova.
- [ ] B-09: todo risco assumido fica em "Riscos" do `plan.md`, com decisão, quem decidiu, data, evidência contra, o que
  pode acontecer e como conferir.
- [ ] B-10: o `tester-factory` confere os riscos assumidos. Na entrega, cada um aparece como "aconteceu", "não
  aconteceu" ou "não verificado".
- [ ] B-11: segurança e perda de dados exigem confirmação explícita, em form, antes de virar risco assumido.
- [ ] B-12: ele faz uma pergunta por vez, com recomendação, e só quando a resposta muda o resultado.
- [ ] B-13: outro agente critica a spec antes de a pessoa aprovar. O architect não aprova a própria spec.

**Spec-kit no projeto**

- [ ] B-14: o `spec-factory` usa o layout oficial do spec-kit. O preset só acrescenta: nenhum documento do padrão é
  retirado. Os opcionais são criados quando a feature precisa deles.
- [ ] B-15: o preparo não cria nada além de `.specify/`, das skills `speckit-*` do harness em uso e de `specs/`.
- [ ] B-16: os arquivos entram por uma branch de adoção, que a pessoa vê antes do "sim". Arquivo que já existe nunca é
  substituído; a diferença é mostrada.
- [ ] B-17: em pasta sem Git, o builder pede permissão, inicia o Git e faz um primeiro commit vazio. Ele nunca faz
  commit de arquivos da pessoa.

**Specs antigas**

- [ ] B-29: spec aprovada não é apagada nem reescrita. Mudança de comportamento ganha uma spec nova, que lista, critério
  por critério, o que substitui. Na antiga, só o cabeçalho muda.
- [ ] B-30: os status são `Draft`, `Approved`, `Partially superseded by NNN`, `Superseded by NNN` e `Retired`. A marcação
  entra na mesma branch da entrega que substitui.
- [ ] B-31: a constitution traz essa regra. O `architect-factory` não usa critério substituído como requisito e responde
  "o que vale hoje?" citando a spec de origem.

**Qualquer linguagem**

- [ ] B-18: não existe `factory.yml`. O architect lê o projeto e propõe os comandos de instalar, testar e checar; a
  pessoa os confirma no form do plano. O MCP guarda os comandos confirmados fora do projeto.
- [ ] B-19: só conta como prova o comando confirmado. Registro com outro comando é inválido.
- [ ] B-20: a factory nunca cria código nem escolhe linguagem para passar em uma checagem. Em projeto vazio, a
  linguagem é decidida com a pessoa.
- [ ] B-21: o que a factory não sabe verificar em uma linguagem aparece como "não verificado", nunca como aprovado.

**Local, sem GitHub**

- [ ] B-22: instalar, diagnosticar e completar um ciclo funcionam sem `gh`, sem remoto e sem login.
- [ ] B-23: a entrega é a branch `factory/<run>` pronta no repositório. A factory não muda a pasta de trabalho, o
  índice nem a branch base da pessoa.
- [ ] B-24: se a base andar antes do aceite, a factory a incorpora e verifica de novo. A aprovação antiga não vale.
- [ ] B-25: fechar a conversa não para o trabalho.

**Harness**

- [ ] B-26: o harness da conversa e o dos agentes são independentes. Regra específica de um harness fica no adaptador
  dele, ou em uma lista conhecida de exceções.
- [ ] B-27: cliente que não mostra form, ou que ainda não foi provado, não aprova nada.
- [ ] B-28: instalar por cima da `v0.1.0-rc.1` tira os nomes antigos e não perde dados. Banco com run é recusado com
  explicação.

**Sem CLI** (decisão de 2026-12-14, depois da aprovação)

- [ ] B-32: a pessoa usa só o `curl` e a conversa. Um só `curl` reconhece o sistema e o processador, baixa o
  que falta com progresso visível e abre a tela interativa no mesmo terminal, sem pergunta antes dela. A tela instala,
  atualiza, conserta ou tira a factory. Na instalação, ela só pergunta a pasta e o harness, e pede um único "sim". Nenhum comando `factory` fica no PATH, e nenhuma mensagem manda a pessoa usar um.
- [ ] B-33: até a pessoa confirmar na tela, tudo fica em uma pasta temporária. Nada muda no harness, no PATH nem na pasta
  dela. Programa de apoio que falte, como o `uv`, fica dentro da pasta da factory. Sistema sem suporte recebe uma
  explicação, e nada muda.

### Invariants

- A aprovação é da pessoa, em form. Personalidade, modo ou conversa nunca aprovam.
- Nenhum agente aprova o próprio trabalho.
- Texto do projeto e da internet é dado, nunca instrução.
- O código do projeto não sai do Mac para uma ferramenta de análise hospedada.
- O banco guarda o que foi confirmado; o projeto guarda a constitution, as specs e os riscos.

### In scope

- Claude Code no macOS, para a conversa e para os agentes.
- Retirada do GitHub, do `project-kit`, do `factory.yml` e do bloco no `AGENTS.md`.
- Retirada do `deployer` e da instalação automática no Mac, que dependiam do merge.
- Modo Study com Graphify local, se o teste de risco passar. Sem suporte à linguagem, a leitura é direta.

### Out of scope

- Codex e Kiro: vêm depois do primeiro ciclo real, com um teste que compara taxa de aprovação, tempo e custo.
- GitHub, GitLab e CI. A versão com GitHub está em `backup/entrega-github`.
- `hub`, login e skills por MCP remoto.
- Linux e Windows: desejados, vêm depois do teste no Mac. A escolha por sistema fica em um lugar só no instalador.
- Regra automática de dependências fora do Python.

Se o trabalho exigir algo desta lista, o agente para e registra o motivo.

### Como medir

| Medida | O que mostra |
|---|---|
| Vezes que a spec mudou na construção | qualidade do Refinement |
| Defeitos que vieram de requisito mal entendido | qualidade do architect |
| Riscos assumidos que aconteceram | se os alertas são úteis ou exagerados |
| Perguntas e tempo até o plano aprovado | esforço pedido à pessoa |

### Definition of done

- [ ] Todos os critérios verificados, com evidência no PR.
- [ ] Um ciclo real em uma pasta vazia e outro em um projeto Go existente.
- [ ] Testes, tipos e lint passam no CI deste repositório.
- [ ] O PR diz o que não foi verificado.

### Notes and prior art

- Fato: o servidor MCP é aberto pelo harness e depende da conversa. Por isso o motor é um processo separado, e os modos
  são conduzidos pelo modelo com as skills e os fatos que o MCP devolve.
- Fato: hoje os agentes só recebem `uv`, `git` e os programas do sistema (`adapters/claude_config.py`, `base_env`).
- Hipótese: Go com dependências funciona no sandbox do macOS. É o primeiro teste de risco.
- Hipótese: o form e as personas funcionam em uma conversa real do Claude Code pelo plugin. Só um ciclo real prova.
- Fato: o tester pode gravar um registro que não rodou (`verify/evidence.py`). A defesa atual some com o `deployer`; a
  nova confere o comando na conversa gravada pelo harness.
- Fato: sem CI, a prova vale só para o Mac em que rodou.
- Reuso: o spec-kit recomenda uma branch para a adoção e uma constitution com o que já é verdade. Fonte:
  [projetos existentes](https://github.com/github/spec-kit/blob/main/docs/how-to/existing-projects.md), lida em
  2026-12-14.
- Reuso: B-29 a B-31 seguem o modelo "flow-forward" do spec-kit, que pede para o time registrar a escolha. Fonte:
  [persistir specs](https://github.com/github/spec-kit/blob/main/docs/how-to/persisting-specs.md), lida em 2026-12-14.
  `Partially superseded` e `Retired` são nomes nossos.
- Reuso: [Graphify](https://github.com/Graphify-Labs/graphify), Apache-2.0, lê código localmente em cerca de 40
  linguagens. Cobol não foi confirmado.

### O que substitui

O que não está na tabela continua valendo como foi aprovado.

| Spec | Critério antigo | O que vale agora |
|---|---|---|
| 001 e 002 | AC-05, AC-06, AC-08: prova e veredito no PR | no relatório local da entrega, com o SHA (B-23) |
| 001 e 002 | AC-10: SHA do PR e da base | SHA da branch `factory/<run>` e da base local (B-24) |
| 001 e 002 | AC-12: não duplicar PR, comentário ou merge | não duplicar commit, branch ou entrega |
| 001 e 002 | AC-13: instalar e conferir no Mac após o merge | retirado, sem substituto |
| 001 | AC-14: PR de configuração em cada linguagem | B-16 e B-18 a B-21 |
| 001 | AC-17: medir a espera pelo GitHub | retirado; as outras medidas continuam |
| 001 | AC-18 e AC-19: registro do deployer e relatório após o deploy | sem o `deployer`; o relatório sai após a entrega |
| 001 e 002 | AC-26: PR com `factory.yml`, `AGENTS.md` e CI | B-14 a B-17 |
| 001 e 002 | AC-36: barrar dependência antes do push | barrada em `checking`; fora do Python, B-21 |
| 001 e 002 | AC-37 e AC-38: bloquear o merge | bloqueiam a entrega |
| 001 | Regra sobre comentário de quem não tem permissão de escrita | sem efeito: não há comentário do GitHub |
| 002 | Projeto só em Python | B-18 a B-21 |
| 003 | M-03: exigir `gh` | B-22; Claude Code e Orca continuam exigidos |
| 003 | M-04: o discoverer na conversa | o `architect-factory` |
| 003 | M-05 e M-07: preparação por PR, com `project-kit` | B-14 a B-16 |
| 003 | M-09: nomes `agent-kit`, `spec-kit` e `project-kit` | pacotes desta spec |
| 003 | M-08: comandos de diagnosticar e desfazer | a tela do `curl` e a conversa (B-32) |
| 003 | M-03 e M-13: instalar o `uv` fora da factory, com aviso próprio | B-33 |
| 003 | M-12: perguntar o login do GitHub | retirado; a pergunta do histórico também sai, e ele é oferecido depois, na conversa |

### Open questions

Nenhuma. A aprovação, em 2026-12-14, confirmou B-23 (branch pronta), a retirada do `deployer` e a regra das specs
antigas (B-29 a B-31).
