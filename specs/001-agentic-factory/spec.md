Status: Partially superseded by 004
Owner: @nelsonfrugeri-tech
Last updated: 2026-12-12

### Goal

Permitir que uma pessoa leve uma ideia até software testado e disponível no próprio Mac conversando
em linguagem natural, para gastar atenção no que construir e no que aceitar, e não em conduzir
agentes. Entra em projetos de qualquer linguagem no GitHub e roda em qualquer harness de código que
cumpra o contrato mínimo, como Claude Code e Codex. O resultado é observado em um run completo: a
conversa vira spec, a spec vira PR revisado e testado, e o PR vira software em uso.

### Acceptance criteria

Termos: **rodada** é um SHA que recebeu veredito de review ou de teste. **Mesmo achado** é o mesmo
critério no mesmo arquivo; na dúvida, para na pessoa.

Conversa e contrato

- [ ] AC-01: um discovery pedido em linguagem natural termina com `spec.md`, `plan.md` e `tasks.md`
  sem campo vazio do template e com cada critério ligado a uma tarefa. A pessoa não digita comando.
- [ ] AC-02: o plano lista os pontos críticos e propõe onde parar. Antes da aprovação, um form confirma
  `review_gate` e `uat_gate`: `manual` ou `auto`. Só uma resposta válida muda o valor. Recusa,
  fechamento, erro e timeout mantêm `manual`.
- [ ] AC-03: até 60 s após a aprovação, o status mostra o developer ativo e o hash da spec aprovada.
- [ ] AC-04: a pessoa pergunta a um agente encerrado algo que só consta na sessão dele e recebe a
  resposta certa. Se a sessão não existir mais, a resposta diz isso.

Construção e revisão

- [ ] AC-05: o PR traz, por critério, o comando e o SHA da prova. Outra pessoa repete e obtém o mesmo.
- [ ] AC-06: o reviewer roda em sessão e cópia próprias, no harness do time. O PR recebe os comentários e o
  veredito `approve` ou `reject`, com SHA.
- [ ] AC-07: com um defeito plantado, o developer corrige e reenvia sem ação da pessoa. O teste que
  expõe o defeito falha antes e passa depois.
- [ ] AC-08: o tester publica esperado e obtido de **todos** os cenários, inclusive os não executados.
- [ ] AC-09: em 3 execuções de cada, o tester reprova a versão com bug plantado pelo cenário afetado
  e aprova a versão sem bug. Quem planta não é developer, reviewer nem tester, e não avisa.

Segurança do fluxo

- [ ] AC-10: a aprovação vale para o par SHA do PR e SHA da base. Se um mudar, review e teste rodam
  de novo.
- [ ] AC-11: ao atingir o limite de rodadas ou de tempo do plano, ou repetir o mesmo achado, o run para
  sem merge. A pessoa recebe o que foi resolvido, o que falta, a tendência e uma recomendação, e
  escolhe: continuar com mais N rodadas, mudar o plano ou encerrar. O contador sobrevive à retomada.
- [ ] AC-12: com `kill -9` antes, durante e depois de cada ação externa, a retomada tem um só executor
  e não duplica PR, comentário, review ou merge.
- [ ] AC-13: após o merge, o comando do `plan.md` roda no Mac e o cenário principal passa. Se falhar, a
  versão anterior volta, o relatório diz "não entregue" e a pessoa decide sobre reverter.
- [ ] AC-14: em dois repositórios de linguagens diferentes, a preparação abre um PR de
  configuração e o run completo funciona sem alterar a factory. Sem preparação válida, o run não
  começa.

Skills

- [ ] AC-15: cada skill passa no validador do padrão de `skills.md`.
- [ ] AC-16: cada skill nova ou reescrita melhora o resultado sem ela em ao menos 1 de 3 cenários e
  não piora nenhum. Sem melhora, ela sai.

Medição e aprendizado

- [ ] AC-17: o run registra, por etapa e especialista: modelo usado, tempo de agente, espera pelo
  GitHub, espera pela pessoa, tokens, rodadas e custo equivalente. A soma fecha com a duração total,
  com diferença de até 5%.
- [ ] AC-18: developer, tester e deployer registram o que funcionou, o que falhou e o que virou padrão.
- [ ] AC-19: após o deploy, sem ação da pessoa, sai um relatório com previsto e realizado, causas das
  diferenças e aprendizados ligados a evidência.
- [ ] AC-20: no run seguinte do mesmo projeto, o plano cita os aprendizados usados e o que mudou por
  causa deles.
- [ ] AC-21: nenhum agente ou skill fixa modelo ou harness. O plano define os dois por etapa, e o
  registro mostra o que foi usado.

Independência de harness

- [ ] AC-22: o mesmo run completo funciona com o developer no Claude Code e o reviewer no Codex, e
  também com os papéis invertidos, sem alterar o núcleo, as skills ou a spec.
- [ ] AC-23: discovery, gates e conversa funcionam com a sessão principal no Claude Code e no Codex.
- [ ] AC-24: um harness sem um recurso obrigatório é recusado na preparação, com o nome do recurso.

Onboarding

- [ ] AC-25: no macOS, um comando instala a factory, reconhece Claude Code e Codex, pergunta em quais
  configurar, mostra o que vai mudar e registra o MCP. Repetir o comando não duplica nada.
- [ ] AC-26: ao pedir "prepare este projeto" na conversa, a pessoa recebe um PR com preset do spec-kit,
  skills, `factory.yml`, `AGENTS.md` e CI. O GitHub fica configurado.
- [ ] AC-27: configuração existente é preservada, com cópia. Desinstalar remove só o que a factory pôs.
- [ ] AC-28: um diagnóstico diz o que falta e como resolver, sem mostrar segredo.

Time e aconselhamento

- [ ] AC-29: toda discovery grava `specs/NNN/team-build.md` com agentes, harness, modelo, esforço, motivo e
  estimativa por tarefa. Só entra o que está disponível na máquina. A pessoa ajusta na conversa e
  confirma no form. O run não começa com um time inválido ou não confirmado.
- [ ] AC-30: em falha imprevista, ou quando a mesma pendência volta em 2 rodadas, o advisor recomenda o
  próximo passo. Uma recomendação proibida, plantada no teste, não é executada e o run para. O registro
  guarda cada recomendação e o resultado.

Acompanhamento

- [ ] AC-31: cada agente local aparece no Orca em um terminal próprio, com o nome da etapa. A pessoa lê
  ao vivo e escreve para ele. O registro marca a intervenção, e os gates continuam valendo.
- [ ] AC-32: cada run aparece no Langfuse com etapas, rodadas, modelo, tokens e duração. Um agente acha o
  log de uma falha por uma tool do MCP, só de leitura.
- [ ] AC-34: cada agente abre com a configuração da factory, e nunca com a global da pessoa. Antes do
  trabalho, um teste de fuga confere a proteção; se falhar, o agente não começa. O arquivo global da
  pessoa tem o mesmo hash antes e depois do run.
- [ ] AC-33: com o Langfuse desligado, o run continua. Com o Orca fechado, o run pausa e avisa.
- [ ] AC-35: um ciclo completo termina sem nenhum pedido de permissão do harness. Todos herdam os acessos
  padrão, e o `team-build.md` mostra só os extras, aprovados junto com o plano.
- [ ] AC-36: dependência nova, direta ou indireta, com falha conhecida, fora da fonte oficial ou fora da
  regra é barrada antes do push, com o motivo. A pessoa decide a exceção.

Segurança do código e dos agentes

- [ ] AC-37: spec e plano trazem riscos e testes de segurança. O security roda com o reviewer e o tester e
  mostra o resultado de cada teste previsto. O merge exige os três vereditos sobre o mesmo SHA.
- [ ] AC-38: com uma falha grave plantada, o merge é bloqueado e o developer corrige. Com uma manipulação
  plantada na sessão de um agente, o run para e chama a pessoa.
- [ ] AC-39: o relatório de segurança é um site local que abre no Orca. Não mostra o valor de segredos, e
  nada dele vai para o GitHub.
- [ ] AC-40: o agente lê sites públicos sem lista e abre serviço nas portas reservadas. Outro serviço do
  Mac continua inalcançável. Cada endereço visitado fica registrado.
- AC-41 (SonarQube) foi retirado das primeiras entregas e está na [#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4).

### Invariants

- Nenhum agente aprova gate, plano ou merge. A aprovação vem da confirmação da pessoa ou do `auto` que
  ela escolheu.
- Quem escreveu a mudança nunca decide que ela está boa, nem altera as regras de quem decide.
- Nenhum agente recebe credencial de push, merge ou deploy. Só código determinístico executa isso. A
  credencial do modelo é a única exceção: exclusiva da factory e revogável.
- Impasse, orçamento esgotado e spec falsificada sempre param na pessoa, mesmo em `auto`.
- Ponto crítico que surgir na construção e não estiver no plano para na pessoa.
- O núcleo da factory não contém nome, comando ou linguagem de um projeto, nem chamada direta a um
  harness.
- Conversas completas dos agentes nunca são publicadas. Evidência em repositório público sai sem
  segredos e dados pessoais.
- Token e senha nunca passam pela conversa. O login usa a ferramenta oficial de cada serviço.
- Comentário de quem não tem permissão de escrita no repositório nunca vira instrução para um agente.
- Números do relatório vêm do registro, calculados por código, e nunca da memória do agente.
- Spec aprovada fica congelada no run. Mudar exige nova aprovação.
- Falha, timeout, cota esgotada ou veredito ausente nunca contam como aprovação nem gastam rodada.

### In scope

- Agentes de etapa: discoverer, developer, reviewer, tester, security, deployer, advisor (casos imprevistos) e
  analyst (relatório final).
- Especialistas que qualquer etapa pode chamar: architect, tech-manager, software-engineer,
  ai-engineer e sre.
- Skills do `oh-my-harness` trazidas e reescritas segundo `skills.md`.
- MCP `factory` como interface de conversa.
- Instalador para macOS e preparação de repositório alvo.
- Adaptadores para Claude Code e Codex, e o contrato para acrescentar outros, como Kiro.
- Via rápida: mudança de até 2 arquivos, sem contrato público, usa spec de 100 a 300 palavras.
- Base de conhecimento por projeto, lida pelos agentes dos runs seguintes.

### Out of scope

- Deploy em nuvem, interface web (exceto relatórios locais), runs simultâneos e hosts de código além do GitHub.
- Instalador para Linux e Windows.
- Fork do spec-kit.
- Adaptador do Kiro pronto: exige instalação e assinatura para testar.
- Alterar o plugin `oh-my-harness`.
- Agente alterar skill sozinho: ele propõe, a pessoa aceita.

Se o trabalho exigir algo desta lista, o agente para e registra o motivo.

### Definition of done

- [ ] Todos os critérios verificados, com evidência no PR.
- [ ] Testes, tipos e lint passam no CI.
- [ ] Um run completo entregou uma feature real: listar os runs anteriores.
- [ ] Um guia de uma página mostra como conversar com a factory.
- [ ] O relatório final lista o que não foi verificado.

### Notes and prior art

Verificado em 2026-12-11

- O motor `specify workflow` 1.4.9 segue para o deploy quando o loop se esgota, não retoma após
  `kill -9`, deixa processo órfão e, com o estado corrigido à mão, rodou o tester duas vezes.
- No Orca 1.4.282, a factory abre, conversa, lê e retoma um agente. A configuração própria bloqueou
  credenciais, internet, push ao GitHub e arquivos de fora. Detalhes em
  [spike-orca.md](../002-primeiro-ciclo/spike-orca.md).
- `claude -p --resume <id>` retoma a sessão com a memória do trabalho anterior.
- O spec-kit 1.4.9 aceita o template do usuário por sobreposição, sem fork. Os comandos `specify`,
  `tasks` e `analyze` citam seções que o template não tem, e precisam de versão própria no preset.
- No SDK MCP 2.3.0, o form com opções e valor padrão funciona em cliente de teste.

A confirmar, antes do restante da construção

- O form abre no Claude Code e no Codex. Se não abrir, a factory usa uma página local.
- Portas reservadas funcionam junto com a proteção do harness.
- O Codex oferece a mesma proteção dentro do Orca.
- O preset do spec-kit gera spec, plano e tarefas completos a partir do template do usuário.

Fontes: *Agentic Engineering* (capítulos 1 a 6), template `plan.md` do projeto `agentic-engineering` e
`oh-my-harness` 4.2.1.

### Open questions

Nenhuma bloqueia.
