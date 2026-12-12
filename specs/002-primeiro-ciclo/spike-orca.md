# Teste: agentes no Orca com a configuração da factory

2026-12-11 · macOS · Orca 1.4.282 · Claude Code 2.1.346 · modelo Haiku · projeto descartável

| Pergunta | Resultado |
|---|---|
| Abrir agente por código, em worktree próprio e terminal visível | passou |
| Mandar segunda mensagem e receber confirmação de que o turno começou | passou |
| Após `kill -9`, retomar a mesma conversa em outro terminal | passou |
| Abertura padrão do Orca é segura | **falhou**: usa `--dangerously-skip-permissions` |
| Config da factory vence a global com bypass, a flag de bypass e uma config hostil no projeto | passou |
| Config global continua igual depois do teste | passou, mesmo hash |
| Orca informa estado e última resposta com a config isolada | só com os hooks do Orca incluídos |

Mesmo script, fora e dentro da proteção. Fora, todos os acessos testados abriram.

| Tentativa do agente | Dentro |
|---|---|
| Ler `~/.zshrc`, `~/.ssh`, config do `gh`, conversas do Claude, outro projeto | bloqueado |
| Obter o token do GitHub, pelo `gh` ou pelo Keychain | bloqueado |
| Acessar a internet, GitHub por https e ssh | bloqueado |
| Controlar o Orca, o Docker ou o Langfuse | bloqueado |
| Escrever na home, em outro projeto, em `.claude/` ou nos hooks do git | bloqueado |
| Ler ou escrever fora do projeto pelas ferramentas Read e Write | bloqueado |
| Editar o projeto, rodar Python e fazer commit | funciona |
| Escrever na área temporária do Claude | **permitido**; nada da factory pode ficar lá |

Não testado: Codex, subir serviço local para o tester, instalar dependências, pessoa escrevendo ao mesmo
tempo que a factory, Mac em repouso e versões novas do Orca. Modelo da configuração:
[spike-orca-settings.json](spike-orca-settings.json). Os caminhos e os hooks do Orca são preenchidos pela factory.
