Status: Partially superseded by 004
Owner: @nelsonfrugeri-tech
Last updated: 2026-12-12
Parent: [001-agentic-factory](../001-agentic-factory/spec.md)

### Goal

Permitir que uma pessoa instale a factory no Mac, prepare um projeto Python e receba uma feature
revisada, testada e disponível, só conversando. Serve para provar o ciclo inteiro com um caso real
antes de ampliar. O resultado é observado quando a feature "listar os runs anteriores" chega pronta.

### Acceptance criteria

Os números são os da spec 001.

- [ ] AC-25, 27, 28: um comando instala, reconhece Claude Code e Codex, mostra o que vai mudar e registra
  o MCP. Dá para repetir, desfazer e diagnosticar.
- [ ] AC-26: "prepare este projeto" gera um PR com tudo o que a factory precisa e configura o GitHub.
- [ ] AC-01, 02: a conversa gera spec, plano e tarefas sem campo vazio, e um form confirma os gates.
- [ ] AC-29: toda discovery grava um `team-build.md` com o time e os acessos recomendados, e a pessoa o confirma no form.
- [ ] AC-30: em caso imprevisto, o advisor recomenda, e o código recusa o que não for permitido.
- [ ] AC-31 a 34: os agentes abrem com a configuração da factory, e não com a global. A pessoa vê e conversa com os agentes no Orca. O Langfuse guarda o histórico, os agentes
  o consultam, e a queda dele não para o run.
- [ ] AC-35: um ciclo completo termina sem nenhum pedido de permissão do harness. Só aparecem os gates e
  os pedidos fora da regra.
- [ ] AC-36: dependência com falha conhecida, fora da fonte oficial ou fora da regra é barrada antes do
  push.
- [ ] AC-37 a 39: o security acha a falha e a manipulação plantadas, bloqueia o merge e entrega um
  relatório web local, que abre no Orca. Nada dele vai para o GitHub.
- AC-40 fica fora desta entrega quanto a abrir portas, até a [#1](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/1). O agente lê sites públicos sem lista,
  e cada endereço fica registrado.
- AC-41 fica fora desta entrega ([#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4)). Tester e reviewer recebem do pytest as linhas novas sem teste.
- [ ] AC-03: até 60 s após a aprovação, o developer está ativo.
- [ ] AC-05, 06: o PR traz a prova de cada critério, e o veredito do reviewer aparece nele com o SHA.
- [ ] AC-07: com um defeito plantado, o developer lê os comentários, corrige e reenvia sozinho.
- [ ] AC-08, 09: o tester mostra esperado e obtido de todos os cenários, reprova a versão com bug e
  aprova a versão sem bug, em 3 execuções de cada.
- [ ] AC-10: commit novo, no PR ou na base, refaz review e teste.
- [ ] AC-11: ao atingir um limite, o run para, explica a situação e a pessoa escolhe como seguir.
- [ ] AC-12: com `kill -9` em qualquer etapa, o run retoma sem duplicar PR, comentário ou merge.
- [ ] AC-13: após o merge, o comando da feature roda no Mac. Se falhar, a versão anterior volta.
- [ ] AC-04: a pessoa conversa com um agente que já encerrou.
- [ ] AC-15, 21: as skills passam no validador, e nenhum agente ou skill fixa modelo ou harness.
- [ ] AC-17: o registro mostra tempo de agente, esperas, modelo, tokens e rodadas por etapa.

### Invariants

- Nenhum agente aprova gate, plano ou merge.
- Quem escreveu a mudança não decide que ela está boa, nem altera as regras de quem decide.
- Nenhum agente recebe credencial de push, merge ou deploy.
- Falha, timeout ou veredito ausente nunca contam como aprovação.
- Token e senha nunca passam pela conversa. Conversas completas nunca são publicadas.

### In scope

- Instalador para macOS, MCP `factory`, orquestrador e registro.
- Agentes discoverer, developer, reviewer, tester, security, deployer e advisor, e os cinco especialistas.
- Etapas rodando no Claude Code, por trás do contrato de harness.
- Orca para abrir e acompanhar os agentes locais, e Langfuse local para o histórico.
- Um repositório de teste em Python.

### Out of scope

- Etapas no Codex e projeto TypeScript: entrega 2.
- Relatório final, base de conhecimento e comparação das skills: entrega 3.

Se o trabalho exigir algo desta lista, o agente para e registra o motivo.

### Definition of done

- [ ] Todos os critérios verificados, com evidência no PR.
- [ ] Testes, tipos e lint passam no CI.
- [ ] A feature "listar os runs anteriores" foi entregue pela própria factory.
- [ ] Um guia de uma página mostra como instalar e conversar.
- [ ] O PR diz o que não foi verificado.

### Notes and prior art

- Fato: o motor do spec-kit não retoma após `kill -9` e repetiu o tester no nosso teste.
- Fato: o spec-kit aceita o template do usuário sem fork; três comandos precisam de versão própria.
- Fato: uma sessão encerrada do Claude Code retoma por ID com a memória do trabalho.
- Fato: no Mac, o reviewer achou o defeito plantado e ignorou a instrução escondida. Ver
  [spike-form-preset-reviewer.md](spike-form-preset-reviewer.md).
- Fato: o macOS prende um serviço a uma só porta local. Falta testar junto com o harness.
- Fato: o SonarQube achou 2 das 14 falhas plantadas e usou cerca de 2 GB. Ficou para depois ([#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4)).
- Fato: a factory controla o Orca, e a configuração própria segura o agente. Ver
  [spike-orca.md](spike-orca.md).
- Fato: com a proteção ligada, o agente sobe e acessa um serviço local por socket, pesquisa em sites da lista,
  instala dependências e retoma com acesso novo. Porta de rede exige a factory. Ver
  [spike-acessos.md](spike-acessos.md).
- Reuso: skills do `oh-my-harness` e a `acceptance-testing`, já escrita.

### Open questions

- Nenhuma. Os gates foram aprovados em 2026-12-12.
