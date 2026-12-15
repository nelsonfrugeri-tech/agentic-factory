# Decisões e pontos em aberto da T2

Base: specs 001 e 002, testes de risco, protótipos e documentação oficial lida em 2026-12-12.
"Fato" foi lido na fonte citada. "Inferência" ainda precisa do teste indicado.

## Precisam da opinião do usuário

| # | O que a pessoa vê | Proposta | Alternativa |
|---|---|---|---|
| U1 | Se o executor morrer com a conversa fechada, o run espera até ela abrir o Claude Code ou o Codex | aceitar nesta entrega | serviço do macOS que religa sozinho: mais uma coisa instalada no Mac |
| U2 | No reviewer e no security, a pessoa lê ao vivo, mas só conversa depois do veredito | aceitar: é o modo que passou no teste de isolamento | modo interativo: cumpre o AC-31 ao pé da letra, mas exige repetir esse teste |
| U3 | Sessão em "alerta" para o run e pergunta à pessoa | aceitar: corrigir o código não apaga o alerta, e houve 1 alarme falso em 12 | devolver ao developer: repetiria o alerta até o limite |

Em 2026-12-12 a pessoa deu autonomia para terminar a entrega. A construção segue as três propostas, e elas
aparecem no relatório final para confirmação.

## Decisões tomadas

| # | Decisão | Descartado | Motivo |
|---|---|---|---|
| D1 | Trava por `flock`, mais número de época | prazo com renovação | o sistema solta na hora da morte, e a época barra escrita atrasada |
| D2 | Só o executor muda o estado; os MCPs gravam pedidos | cada processo escreve | uma só ordem de eventos |
| D3 | Dois servidores MCP, com interfaces diferentes | um servidor com parâmetro de papel | o agente não pode se declarar pessoa |
| D4 | Tool de aprovação não recebe a resposta | parâmetro `approve` | a conversa principal também é um modelo |
| D5 | Testar hooks de `Elicitation` e recusar o form se algum decidir | recusar sempre que houver hook | fato: um hook pode aceitar sem diálogo. Fato: o Orca instala um que só observa, e recusar pela presença impediria todo form |
| D6 | Veredito só no SQLite | arquivo JSON do protótipo | uma só fonte; o método de hash é o mesmo |
| D7 | Push sai de um espelho da factory (substituída por D48: não há push) | push a partir do worktree | o agente escreve no `.git` do projeto |
| D8 | Cobertura vem do artefato do CI (substituída por D48: não há CI do projeto) | rodar `pytest` no orquestrador | código do PR não roda fora da proteção |
| D9 | Base nova é juntada ao PR, o que cria outro SHA (substituída em parte por D48: a base é juntada à branch `factory/<run>`) | só refazer os vereditos | testa o que de fato vai para a base |
| D10 | Caminhos protegidos param na pessoa | confiar na instrução ao developer | ele não pode mudar as regras de quem o avalia |
| D11 | Developer e tester interativos; os outros com saída por schema | todos interativos | fato: `--json-schema` só funciona no modo sem interação |
| D12 | O código faz a entrega; o deployer só explica a falha (substituída por D48) | deployer executa | agente não recebe deploy |
| D13 | Um developer por run, com especialistas | uma sessão por tarefa | um worktree, um PR e um contexto |
| D14 | `review_gate` manual pergunta só quando os três aprovam | perguntar a cada reprovação | mantém a correção automática do AC-07 |
| D15 | Custo só quando o harness informa | tabela de preços própria | a tabela envelhece e vira número falso |
| D16 | Perguntar a agente encerrado usa cópia da sessão | retomar a original | a conversa é evidência do security |
| D17 | Limite de turno por papel: 15, 45 ou 60 min | sem limite | estimativa, sem histórico; rever após o primeiro run |
| D18 | Um só run ativo no Mac | um por projeto | runs simultâneos estão fora do escopo |
| D19 | Projeto com menos de 730 dias entra só como dependência indireta de uma direta aprovada, com aviso | recusar sempre | o SDK oficial do MCP, o pydantic e o mypy dependem de projetos novos dos mesmos autores |
| D20 | O instalador edita o arquivo documentado do harness (substituída por D29 no Claude Code; vale para o Codex, desligado) | `claude mcp add` e `codex mcp add` | só assim o nosso código garante que o resto do arquivo fica igual, byte a byte |
| D21 | Aviso de dependência vai em `problems`, com o prefixo `aviso: ` | campo novo | quem decide é o `status`; o aviso só informa |
| D22 | Lockfile ilegível ou ausente é `VIOLATION` | `UNVERIFIABLE` | tentar de novo não resolve; a pessoa decide |
| D23 | O buscador de segredos recebe só o texto novo, sem nome de arquivo | varrer a pasta | as regras padrão pulam arquivos pelo nome, e o agente escolhe os nomes |
| D24 | `start_discovery` devolve em `guide` o texto da skill `discovery` (substituída por D30) | instalar a skill no harness ou no projeto da pessoa | funciona em qualquer harness, e a versão é sempre a da factory |
| D25 | A pasta da feature é a que `start_discovery` informa (substituída por D53: vale a de `start_feature`) | o comando do spec-kit escolhe o nome | a conferência e a aprovação leem essa pasta |
| D26 | O agente pode compilar pacote dentro da sandbox; a regra "só pacote pronto" é cobrada no `uv.lock`, antes do push (substituída em parte por D48: a cobrança é em `checking`) | `UV_NO_BUILD=1` no agente | com ela, nem o próprio projeto instala; a sandbox já limita o que a compilação alcança |
| D27 | A pessoa confia na pasta do projeto abrindo o Claude Code nela uma vez | responder ao aviso por ela, ou login próprio da factory | a confiança é da pessoa; quem conversa no projeto já passou por isso |
| D28 | A entrega instala com `--exclude-newer '7 days'` (substituída por D48: a entrega não instala nada) | seguir o `uv.lock` | `uv tool install` ignora o lock; assim a espera mínima vale também na entrega |
| D29 | O Claude Code recebe a factory por um plugin gerado em `FACTORY_HOME` | editar `~/.claude.json`; plugin versionado | traz MCP, skills e discoverer juntos; caminho e ferramentas dependem do Mac |
| D30 | `start_discovery` aponta para a skill `agentic-factory:discovery` (substituída por D53) | devolver o texto em `guide` | a skill já vem no plugin; o texto entraria duas vezes na conversa |
| D31 | A integridade usa o `RECORD` do wheel | manifesto próprio | o build já o gera, e ele fica fora da pasta do kit |
| D32 | O plugin dos agentes se chama `factory-agent` | o mesmo nome do plugin da conversa | com nomes iguais, um vazamento ficaria escondido |
| D33 | A versão instalada é uma tag protegida (substituída por D38) | SHA dentro do script | o script não pode conter o SHA do próprio commit |
| D34 | O engine fica em `src/factory` | uma pasta `engine/` | mover só mudaria imports |
| D35 | O Codex fica desligado na escolha, com o código mantido | apagar o código | entrega futura |
| D36 | Desfazer devolve a cópia de `settings.json` quando, sem as entradas da factory, o conteúdo é o mesmo | comparar o hash de antes e depois | o hash de depois se perde se a instalação morrer logo após o Claude Code gravar |
| D37 | Programa, Python, agentes e dados ficam em uma raiz escolhida pela pessoa | pastas padrão do uv; arquivo de ponteiro | a pessoa vê e apaga tudo em um lugar; a posição do programa já diz a raiz |
| D38 | O site publica só o instalador, com o commit gravado pelo workflow da tag | instalar pela tag; publicar de uma branch | mover a tag não muda o que já foi publicado |
| D39 | O instalador roda em pasta temporária e só instala depois do "sim" | instalar e depois perguntar | cancelar não deixa sobra, e ele conserta um programa quebrado |
| D40 | Uma só lista, com setas, espaço e Enter, feita com `termios`; sem ele, a resposta é por número | biblioteca de terminal; só número | foi o que a pessoa pediu; a biblioteca padrão basta, e o terminal sempre volta ao normal |
| D41 | A entrega da própria factory chama o uv direto | subcomando `factory update` | voltar atrás não pode depender do programa que quebrou |
| D42 | O plugin e o servidor da conversa se chamam `agentic-factory`; o comando continua `factory`. O instalador tira o plugin com o nome antigo, e `open_security_report` virou `security_report` | manter `factory` | é o nome do produto e foi pedido pela pessoa; com o prefixo novo, o nome antigo da ferramenta passaria dos 64 caracteres aceitos pela API |
| D43 | O servidor da conversa se chama `builder-factory`, o que substitui D42 só nesse nome; o produto, a pasta raiz e o plugin continuam `agentic-factory`, e o comando, `factory`. `agent-kit` virou `team-factory`, `spec-kit-preset` virou `spec-factory` e o `discoverer` virou `architect-factory`. Quem tem papel no time leva o sufixo `-factory`, e o valor de `AgentRole` é esse nome; o `deployer` fica como está até sair | nome curto no código e tabela de tradução para o nome da persona | um nome só no arquivo do agente, no `team-build.md`, no registro e nas mensagens; o sufixo separa o `architect-factory`, que conversa, do especialista `architect` (spec 004) |
| D44 | O contrato passa a ter os tipos, estados e o banco versão 2 da spec 004 ao lado dos do fluxo com GitHub, que saem no commit 3.5. O projeto tem chave aleatória, e o primeiro commit é o mais antigo entre as raízes de todas as referências | trocar tudo de uma vez; usar `OWNER/REPO` como chave; usar a raiz da branch atual | cada commit deixa a suíte passando; projeto local não tem remoto; a raiz da branch atual mudaria com a branch |
| D45 | A pessoa usa só o `curl` e a conversa; `factory` vira um executável interno, fora do PATH. O uv fixado é sempre baixado, conferido e guardado em `tools/uv`. Substitui D41 e a parte do comando em D42 e D43 | comandos `install`, `uninstall`, `doctor` e `home`; usar o uv que a pessoa já tem | foi pedido pela pessoa (spec 004, B-32 e B-33); o uv dela pode ser antigo ou ter outra configuração |
| D46 | A instalação existente é achada pelo plugin no Claude Code e, sem ele, em `~/agentic-factory` | link no PATH; arquivo novo na pasta pessoal | o Claude Code já guarda a pasta, e nada mais fica na pasta da pessoa |
| D47 | `TEST_VERSION`, em `contracts.py`, trava o preparo de projeto e o começo de feature na versão de teste | publicar sem trava | o preparo atual ainda põe `factory.yml` e CI no projeto, o que a spec 004 proíbe |
| D48 | O run termina em uma branch `factory/<run_id>` pronta no repositório da pessoa. Saem do contrato e do código o GitHub, o PR, o CI do projeto, o merge, a entrega automática e o `deployer`, com estados, eventos, tipos, o campo `pr` e a coluna do banco versão 2, que ainda não tinha sido publicada. Substitui D12 e as partes de D44 que mantinham os dois fluxos. Os schemas de saída perdem `pr` e mantêm o número: as skills dizem qual é ele, e nenhuma saída antiga é lida de novo | manter o PR como opção; subir o número dos schemas | um só caminho, que funciona sem remoto e sem rede; juntar é decisão da pessoa, com os comandos dela. Custo: até o commit 4.3, a factory não tem prova própria dos testes do projeto, que antes vinha do CI, e a entrega diz isso |
| D49 | `deliveries/` e `mirrors/` saem da lista de dados da raiz e da lista que os agentes não escrevem. Pasta com só um deles não é tratada como da factory. O `factory.yml` deste repositório sai; o CI e o Pages dele ficam | manter os nomes para uma raiz antiga | eram o registro da entrega no Mac e o espelho do GitHub, que nada cria desde D48. Na `v0.1.0-rc.1`, só um run os criava (`orchestrator/deliver.py` e `github/mirror.py`), e a tela recusa banco com run antes de instalar (spec 004, B-28). Quem apagou o banco à mão fica com a pasta, sem perda de dado. O `factory.yml` deste repositório não tinha mais leitor |
| D50 | O spec-kit oficial, com o preset da factory, entra no projeto por uma branch `factory/adopt-<base12>`, que a pessoa vê no form e junta. Só entram `.specify/`, as skills `speckit-*` do harness em uso e `specs/`; arquivo que já existe fica como está, e a diferença é mostrada | PR de configuração com `factory.yml`, CI e bloco no `AGENTS.md`; gravar direto na branch da pessoa | o projeto fica no padrão do spec-kit, sem arquivo da factory (spec 004, B-14 a B-16). O próprio spec-kit recomenda uma branch para a adoção; a fonte está nas notas da spec 004 |
| D51 | A constitution vale pelo que está em commit na branch base. O form aprova esse conteúdo, e o hash dele fica no banco. Commit novo com outro conteúdo pede nova aprovação. Quem faz o commit é a pessoa | aprovar a cópia da pasta | a pasta muda sem registro, e os agentes trabalham a partir do commit. A factory nunca faz commit de arquivo da pessoa (B-17) |
| D52 | Os forms aparecem só na conversa principal. A regra fica nas skills e nas personas, sem trava em código | o MCP recusar a chamada que vem de um subagente | o servidor não distingue a conversa principal de um subagente dela. A aprovação continua só no form, e nenhuma tool recebe a resposta (D4). Não provado: como o Claude Code mostra um form pedido de dentro de um subagente |
| D53 | `start_feature` substitui `start_discovery`: a pessoa confirma o objetivo, em uma frase, no form, e ele vai na instrução de cada agente. A pasta da feature é a que `start_feature` devolve | começar a feature com a ideia, sem form | nenhuma spec nasce sem objetivo confirmado (spec 004, B-06) |
| D54 | `TEST_VERSION` sai de `contracts.py`, com a recusa das tools que começam algo e o aviso da tela. Substitui D47 | manter a trava com `None` | o motivo de D47 deixou de existir: desde D50, a adoção só põe `.specify/`, as skills `speckit-*` e `specs/`. Um valor que ninguém liga é código morto |
| D55 | `IsolationReport` ganha `advice`, opcional: o adaptador do harness diz o que a pessoa faz para a conferência passar, e a parada `isolation_failed` mostra o texto. O do Claude Code cobre a pasta em que ele ainda não confia | só o nome da conferência; texto por conferência no orquestrador | no ciclo real de 2026-12-15, a parada dizia só `folder_trusted`, e a pessoa não tinha como saber o que fazer. A regra é do Claude Code, então o texto fica no adaptador dele (spec 004, B-26) |
| D56 | `project_status` devolve em `run`, sem run ativo nem rascunho, o último run do projeto que terminou; `PersonRegistry` ganha `last_ended` | campo novo; `run_status` sem número achar o último run | no ciclo real de 2026-12-15, depois da entrega, `run` vinha nulo e `run_status` pedia o número do run. Uma conversa nova não achava a entrega nem a mensagem de como juntar (spec 004, B-25). O campo e o formato continuam os mesmos |
| D57 | A etapa de segurança recebe, antes de cada teste de segurança, os cenários de que ele depende, e os roda. O veredito e as contagens continuam só com os testes de segurança. O `check_report.py` do tester recusa campo fora do formato do relatório, como o código já recusava | deixar o teste de segurança sem a dependência; aceitar campo extra no script e recusar só no código | no ciclo real de 2026-12-15 (projeto Go), S-07 e S-08 dependiam do build S-10, que não ia para a etapa. O programa não existia, e os dois falharam duas rodadas sem defeito no produto. Na mesma rodada, o tester pôs `summary` no relatório: o script disse que estava válido, e o código jogou a tentativa fora |
| D58 | A pergunta do UAT diz o que rodar antes do cenário principal: os cenários de que ele depende, como o build | mandar a pessoa rodar só o comando principal | no ciclo real Go de 2026-12-15, o UAT mandou rodar `bin/ids -n 3` no worktree, mas `bin/` é saída do build (S-10), fica fora do Git e não existia ali |

## Contradições e critérios que não dão para testar como escritos

| # | Ponto | Resolução no contrato | Quem age |
|---|---|---|---|
| C1 | AC-06 diz `reject`; o protótipo usa `request_changes` | vale a spec; schema do reviewer sobe para a versão 2 | T7 |
| C2 | "Mesmo achado" é critério mais arquivo, mas o schema testado não tem critério | campo `criterion` obrigatório | T7 |
| C3 | O reviewer lê os critérios no corpo do PR, escrito pelo developer | recebe spec e cenários do registro | T7 |
| C4 | Achado repetido: o AC-11 manda parar, e o AC-30 chama o advisor | para na pessoa, com a recomendação do advisor | T3 |
| C5 | AC-17: a soma das etapas não fecha com a duração quando três agentes rodam juntos | duas contas: relógio e tempo de agente | T3 |
| C6 | AC-31 pede escrever ao agente; o reviewer testado não aceita texto durante o trabalho | ver U2 | usuário |
| C7 | AC-04 exige sessão retomável; o protótipo usa `--no-session-persistence` | a factory não usa essa opção; repetir o teste de isolamento | T7, T10 |
| C8 | O security roda em paralelo, mas lê sessões que ainda não acabaram | duas fases | T10 |
| C9 | O protótipo bloqueia sessão em alerta; a spec só trata falha grave e manipulação | ver U3 | usuário |
| C10 | `team-build.md` não traz modelo por etapa, e o AC-21 exige isso | novo bloco `stages` | T6 |
| C11 | O `team-build.md` da 002 usa "sessão principal" e `model: session` | vale só para esta construção; o leitor recusa em runs | T6 |
| C12 | O template pede limite igual à soma dos pessimistas; o plano aprovado usa 8,5 h contra 10,4 h | limite próprio em `limits`; corrigir o template e o verificador de documentos | T6 |
| C13 | O tester precisa de `scenarios.json`, que nenhuma etapa cria | nasce na discovery e é aprovado com o plano | T6 |
| C14 | AC-37 pede testes de segurança no plano; o template não tem esse lugar | cenários com `kind: security` | T6 |
| C15 | AC-13 cita o comando do `plan.md`; o plano manda usar `factory.yml` e voltar pela tag, que ninguém cria (substituída: a spec 004 retira o AC-13 e o `factory.yml`) | comando no `factory.yml` e volta pelo SHA da última entrega boa | T3, T5 |
| C16 | `access.yml` versão 2 libera portas, mas o AC-40 está fora | `local_service` negado; a T4 publica uma versão nova do padrão sem portas | T4 |
| C17 | A decisão 17 da 001 prevê página local se o form falhar | fora desta entrega; sem form, nada é aprovado | T4 |
| C18 | O plano não dá dona ao adaptador do Claude Code, ao veredito do tester, à entrega local e ao `pyproject.toml` | T4, T7, T3 e T8 | T8 |
| C19 | `access.yml` exige licença, abandono e avisos do GitHub; o protótipo não confere | construir e testar | T4 |
| C20 | O teste do protótipo do reviewer importa `mkgh`, que não está no repositório (sem efeito desde D48: não há GitHub) | recriar o GitHub falso | T7 |
| C21 | `access.yml` proíbe enviar dados pelo terminal, mas o terminal alcança o PyPI | risco residual: um endereço pode levar dados; o security lê os comandos | T10 |

### Leitura testável de cada critério

| Critério | Como medir |
|---|---|
| AC-03 | do horário da resposta no form até a confirmação de que o primeiro turno do developer começou |
| AC-12 | "antes, durante e depois" são os quatro `CrashPoint`, em cada `ActionKind` |
| AC-12, retomada | começa com a conversa aberta, conforme U1 |
| AC-34, hash global | `settings.json` e `CLAUDE.md` do Claude Code e `config.toml` do Codex. Inferência: `~/.claude.json` muda com o uso normal e fica fora |
| AC-35 | zero pedidos nas sessões abertas pela factory; a conversa principal segue a configuração da pessoa |
| AC-30 | o advisor de teste devolve uma ação fora da lista; o registro mostra `refused_forbidden` |

A feature "listar os runs anteriores" não pode ser construída antes: será a entrega real da própria factory.
Por isso `run_status` mostra só o run ativo ou o informado.

## A confirmar na construção

| Inferência ou lacuna | Teste | Dona | Se falhar, ou resposta |
|---|---|---|---|
| O Orca abre terminal em pasta que não é worktree | abrir o reviewer em `work/` | T4 | **Respondido:** não abre sozinho; funciona com a pasta `runs/` registrada no Orca, o que o adaptador faz |
| `--session-id` funciona com a configuração isolada | abrir, matar e retomar | T4 | **Respondido:** sim, sem interação, inclusive matar e retomar; falta o modo interativo |
| O reviewer continua isolado com a sessão gravada | repetir as 5 tentativas de fuga | T7 | **Respondido:** sim, 5 de 5 fugas negadas |
| Tokens e especialistas aparecem na conversa interativa | comparar com uma execução sem interação | T4 | **Em parte:** aparecem sem interação e batem com o total do harness; falta o modo interativo |
| Teste de fuga cabe nos 60 s do AC-03 | medir | T4 | **Respondido:** 3 a 6 s por papel; o pior caso foi 8,5 s |
| Listas da configuração global não se somam às da factory | config global com permissão e hook plantados | T4 | **Respondido:** permissão, hook e MCP plantados não entraram |
| O relógio monotônico para quando o Mac dorme | pôr para dormir durante um run | T3 | detectar por salto entre ciclos |
| A proteção da branch existe no plano do GitHub em uso (sem efeito desde D48) | `configure_repository` | T5 | o código confere a base antes do merge, com uma janela curta de risco |

## Risco aceito

Quem controla a conta da pessoa no Mac pode alterar o registro ou usar o `gh`. A separação protege contra os agentes da
factory, e não contra outros programas da pessoa. Com `uat_gate = auto`, código mesclado roda no Mac sem
confirmação; por isso o padrão é `manual`. (Desde D48, a factory não instala nem roda nada no Mac depois do aceite;
o padrão `manual` continua.)

## Referências

- [Claude Code: hooks](https://code.claude.com/docs/en/hooks), seções Elicitation e ElicitationResult
- [Claude Code: CLI](https://code.claude.com/docs/en/cli-reference), opções de sessão, schema e configuração
- [GitHub REST: pull requests](https://docs.github.com/en/rest/pulls/pulls), `sha` no merge e resposta 409
