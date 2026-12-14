# Plano técnico: módulos e instalador

Gates: review_gate = auto · uat_gate = manual. Autor do desenho: agente `architect`, com ajustes da sessão principal.

**Decisão central:** os movimentos são de pastas, e o engine fica em `src/factory`. O plugin da conversa é gerado em `FACTORY_HOME`. A integridade usa o `RECORD` do wheel, sem manifesto novo. Nada foi executado: li código e documentação.

> **A seção 10 vale sobre as outras.** Ela mudou o comando de instalar, a pasta da factory e as perguntas. O que ela
> substituiu foi retirado daqui ou está marcado com "Substituído".

## 1. Pastas e movimentos

| De | Para |
|---|---|
| `agents/`, `skills/` | `agent-kit/agents/`, `agent-kit/skills/` |
| `preset/{preset.yml,commands,templates}` | `spec-kit-preset/factory-cycle/` |
| `templates/{spec,plan,tasks}-template.md` | apagar: são cópias, e um teste exige a igualdade |
| `templates/{team-build-template.md,scenarios-template.json}` | `tests/documents/fixtures/templates/` (nenhum código de `src` os lê) |
| `src/factory/setup/templates/*` | `project-kit/` |
| novos | `installer/install.sh` e um `README.md` em `installer/`, `agent-kit/`, `spec-kit-preset/`, `project-kit/` e `src/factory/` |

- Mover o Python do engine só mudaria imports. `defaults/` e `infra/` pertencem ao engine e ficam na raiz.
- O README do preset fica fora de `factory-cycle/`, para não ir ao projeto da pessoa.
- `hub` aparece só na tabela do README da raiz, como entrega futura.

```toml
[tool.hatch.build.targets.wheel.force-include]
"agent-kit" = "factory/_assets/agent-kit"
"spec-kit-preset" = "factory/_assets/spec-kit-preset"
"project-kit" = "factory/_assets/project-kit"
"defaults" = "factory/_assets/defaults"
# as duas linhas de infra ficam; em per-file-ignores: "agent-kit/skills/**"
```

| Onde trocar o caminho | Arquivos |
|---|---|
| Código | `adapters/claude_config.py`, `orchestrator/agents.py`, `verify/{review,tester}.py`, `security/verifier.py`, `mcp_server/desk.py`, `setup/prepare.py` (`TEMPLATES = assets_dir() / "project-kit"`) |
| Testes | `adapters/{adapter_lab,test_claude_config,test_real}.py`, `documents/{test_check,test_templates}.py`, `integration/{factory_agents,test_package,test_repository}.py`, `mcp_server/test_person.py`, `orchestrator/fakes.py`, `security/{model_matrix,test_verifier}.py`, `setup/conftest.py`, `skills/*`, `verify/live/*` |
| Texto | `agent-kit/skills/SOURCES.md` (links relativos), `preset.yml` (descrições) |

## 2. Plugin da conversa

**Gerado na instalação**, por três motivos: o MCP precisa do caminho completo de `factory`, precisa de `FACTORY_HOME`, e os agentes usam nomes neutros de ferramentas.

```text
$FACTORY_HOME/claude-plugin/
├── .claude-plugin/marketplace.json
└── factory/
    ├── .claude-plugin/plugin.json
    ├── .mcp.json
    ├── agents/discoverer.md
    └── skills/<cada skill listada no discoverer>/
```

```json
{"name": "agentic-factory", "description": "Factory instalada neste Mac", "owner": {"name": "agentic-factory"},
 "plugins": [{"name": "agentic-factory", "source": "./agentic-factory"}]}
```
```json
{"name": "agentic-factory", "version": "<versão do pacote>", "description": "Conversa com a agentic-factory"}
```
```json
{"mcpServers": {"agentic-factory": {"command": "/caminho/completo/factory", "args": ["mcp"],
  "env": {"FACTORY_HOME": "/caminho/completo"}}}}
```

- **Sem cópia em cache.** Plugin de caminho relativo, em marketplace local, é lido no lugar ([loading](https://code.claude.com/docs/en/plugins/loading.md)). Atualizar é regravar os arquivos e abrir outra conversa.
- **Discoverer.** O gerador remove `tools`: valem as permissões da conversa. Um subagent não consegue perguntar à pessoa. Por isso, a `description` deve dizer que ele serve para abrir a conversa inteira (`claude --agent agentic-factory:discoverer`). No uso comum, vale a skill `agentic-factory:discovery`. O corpo deixa de mandar chamar especialistas, que não existem ali.
- **Skills de apoio.** `evidence`, `research` e `architecture` entram com a `description` começando por "Only during a factory
  discovery." O gerador põe a frase; o arquivo do kit não muda. Sem isso, elas agiriam em todos os projetos da pessoa.
- **`guide` sai da resposta.** Entra `"skill": "agentic-factory:discovery"`. Apague `discovery_guide()` e ajuste `_INSTRUCTIONS`, a docstring e o passo 1 da skill. A fonte única é `agent-kit/skills/discovery/SKILL.md`.
- **Choque de nome.** Um plugin de `--plugin-dir` substitui em silêncio o instalado de mesmo nome. Isso esconderia um vazamento, porque `_session_checks` só confere nomes. Mude `PLUGIN` para `"factory-agent"`: se o da conversa vazar, a lista terá dois itens, e o agente não abre. Nenhum prompt usa o prefixo `factory:`.
- **Brecha a fechar em `hooks.py`.** O servidor passa a se chamar `plugin:agentic-factory:agentic-factory`, e as tools, `mcp__plugin_agentic-factory_agentic-factory__*`. Hoje, um hook de `Elicitation` com matcher `plugin:agentic-factory:agentic-factory` não seria testado e poderia responder o form. A documentação não diz qual nome o hook recebe. Teste os dois nomes, no matcher e no pedido de mentira.

## 3. Registro no Claude Code

Rode com `cwd=FACTORY_HOME` e confie no código de saída e na lista final, não no texto.

| Ação | O que faz |
|---|---|
| Instalar | grava os arquivos; copia `settings.json`; salva o estado; `claude plugin marketplace add <pasta> --scope user`; `claude plugin install agentic-factory@agentic-factory --scope user`; confere com `claude plugin list --json` |
| Repetir | arquivos iguais, plugin ligado e sem `errors`: nada a fazer. Se desligado, `claude plugin enable` |
| Atualizar | regrava só os arquivos |
| Doctor | compara os arquivos com o que seria gerado; confere a lista, o executável e outro plugin chamado `agentic-factory` |
| Desfazer | `claude plugin uninstall agentic-factory@agentic-factory --scope user`; `claude plugin marketplace remove agentic-factory`; apaga a pasta |

- **Volta ao original.** Guarde o hash de `settings.json` antes e depois de instalar. Se ele não mudou desde então, o desfazer devolve a cópia, byte a byte. Se mudou, fica o resultado do Claude Code. Os índices em `~/.claude/plugins/` são dele e podem continuar, vazios.
- **Sem `claude` ao desfazer:** pare, mostre os dois comandos e preserve o estado.
- **Entrada antiga: sem migração.** Um servidor de usuário com o mesmo comando vence o do plugin. Se `mcpServers.factory` existir em `~/.claude.json`, o instalador para antes de mudar algo e mostra `claude mcp remove --scope user factory`. Apague o editor JSON da classe `ClaudeCode`.
- **Estado.** Campo `plugin` em `install.json`. `check_home` passa a conhecer `claude-plugin`. Substituído: a versão do arquivo é 1, porque nenhuma outra foi publicada.
- **Pré-requisitos (M-03).** `factory install` lista de uma vez o que falta entre Claude Code, Orca e `gh`, e para sem mudar nada. `gh` sem login só avisa. A versão mínima, 2.1.319, sai do adaptador para `contracts.py` como `CLAUDE_MIN_VERSION`.

## 4. Integridade

O hatch grava o SHA-256 de cada arquivo no `RECORD`, durante o build. O `RECORD` do `.venv` deste repositório, instalado pelo uv, traz os hashes dos assets. Ele fica fora da pasta do kit, então editar um arquivo não muda o hash.

```python
# src/factory/assets.py; a seção 10 acrescenta restore(assets), o comando que repõe a mesma versão na raiz
def kit_problems(assets: Path) -> tuple[str, ...]:
    """Arquivos diferentes do wheel. Vazio: íntegro, ou repositório aberto, em que o git é a referência."""
```

- Se `assets.name != "_assets"`, devolve vazio. Senão, lê `assets.parents[1]/agentic_factory-*.dist-info/RECORD`. `RECORD` ausente ou ilegível é problema.
- Confere todo arquivo `factory/` do `RECORD`, o que inclui `access.yml` e o verificador de sites. Arquivo **a mais** em `agent-kit/` também é problema: um `.md` novo viraria especialista. Ignora `__pycache__` e `.DS_Store`.
- Conferência em `orchestrator/agents.py`, em dois pontos: no início de `start()`, antes de gravar o pedido; e em `_spec()`, antes de `prepare()`. Só em `open()` seria tarde, porque o texto adulterado já estaria gravado no pedido.
- Erro: `PermanentError`, que já vira a decisão `unforeseen`:

```text
A factory não abriu o agente: <arquivo> está diferente da versão oficial.
Para restaurar, rode no terminal: <o comando de restore(assets)>
Depois, escolha tentar de novo.
```

`doctor` e `diagnose` mostram o mesmo. A cópia em `claude-plugin/` não é usada por nenhum agente do run. Se mudar, o doctor manda rodar `factory install`.

## 5. `installer/install.sh`

**Substituído pela seção 10.** O script e os dois comandos que estavam aqui instalavam antes de perguntar e não valem
mais. O script atual é [`installer/install.sh`](../../installer/install.sh), e o comando da pessoa está no
[guia](../../docs/guide.md).

Do desenho antigo ficam: tudo entre chaves, para um download cortado não executar nada; o uv em versão fixa, com o
SHA-256 conferido; e o `uv` e a linha no PATH, que continuam depois do desfazer.

## 6. Codex

Em `harnesses.py`: `OFFERED: Final = frozenset({"claude-code"})`. O Codex aparece na lista da seção 10, sem poder ser marcado. `--harness codex` para com a frase "Codex: em uma entrega futura". `Codex` e `register.py` ficam; os testes deles ampliam `OFFERED` com `monkeypatch`. O doctor ignora o Codex.

## 7. Documentos

**`docs/contracts.md`**

Seção 1, no lugar das linhas de `agents/`, `skills/` e `defaults/`:

```markdown
| `agent-kit/`, `src/factory/setup/conversation.py` | ai-engineer |
| `installer/`, `spec-kit-preset/`, `project-kit/`, `defaults/`, `infra/` | software-engineer |
```

Depois das assinaturas:

```markdown
`factory.assets.assets_dir()` devolve a pasta com `agent-kit/`, `spec-kit-preset/`, `project-kit/`, `defaults/` e
`infra/`. `factory.assets.kit_problems(assets)` compara os arquivos instalados com o `RECORD` do wheel; vazio quer
dizer íntegro. `setup.conversation.plugin_files(assets, command, home, version)` devolve os arquivos do plugin da
conversa, sem gravar nada.
```

Em "Quem pode importar quem":

```markdown
| `setup`, `orchestrator` | também `assets` |
```

Seção 5, "Registrado por" do servidor `agentic-factory`: `plugin agentic-factory@agentic-factory, posto pelo instalador`. Na regra 5, acrescente:

```markdown
O servidor da conversa vem de um plugin e se chama `plugin:agentic-factory:agentic-factory`. A conferência testa esse nome e `agentic-factory`.
```

Em `start_discovery`, troque `guide` por: `skill` (`agentic-factory:discovery`, o roteiro que a conversa segue).

Seção 6: `├── claude-plugin/    marketplace local e plugin da conversa, gerados`. Seção 7:

```markdown
| Integridade | arquivo do kit mudado, ausente ou a mais: nenhum agente abre, e a mensagem traz o comando |
```

**`docs/decisions.md`**: marque D20 como "substituída por D29 no Claude Code; vale para o Codex, desligado", e D24 como "substituída por D30". Acrescente:

```markdown
| D29 | O Claude Code recebe a factory por um plugin gerado em `FACTORY_HOME` | editar `~/.claude.json`; plugin versionado | traz MCP, skills e discoverer juntos; caminho e ferramentas dependem do Mac |
| D30 | `start_discovery` aponta para a skill `agentic-factory:discovery` | devolver o texto em `guide` | a skill já vem no plugin; o texto entraria duas vezes na conversa |
| D31 | A integridade usa o `RECORD` do wheel | manifesto próprio | o build já o gera, e ele fica fora da pasta do kit |
| D32 | O plugin dos agentes se chama `factory-agent` | o mesmo nome do plugin da conversa | com nomes iguais, um vazamento ficaria escondido |
| D34 | O engine fica em `src/factory` | uma pasta `engine/` | mover só mudaria imports |
| D35 | O Codex fica desligado na escolha, com o código mantido | apagar o código | entrega futura |
```

Substituído: a D33, que instalava pela tag, deu lugar à D38.

## 8. Divisão do trabalho

1. **software-engineer, sozinho:** os movimentos da seção 1, em um commit, com a suíte verde.
2. **Em paralelo**, com esta assinatura fixa: `plugin_files(assets: Path, command: str, home: Path, version: str) -> dict[str, bytes]`, com chaves relativas a `claude-plugin/`.
3. **software-engineer:** integração e suíte completa.

| Parte | Arquivos depois do passo 1 |
|---|---|
| ai-engineer | `agent-kit/**`, `setup/conversation.py`, `mcp_server/{desk,person,hooks}.py`, `tests/setup/test_conversation.py`, `tests/mcp_server/**`, `tests/skills/**` |
| software-engineer | todo o resto, inclusive `setup/claude_plugin.py` (comandos), `assets.py`, `adapters/`, `orchestrator/`, `installer/`, `contracts.py` e `docs/` |

| Critério | Teste exigido |
|---|---|
| M-01 | programas falsos: Linux não chama nada; o script cortado em cada linha não chama nada; hash errado do uv para |
| M-02 | a lista mostra o Codex como futuro, e ele não pode ser marcado; `--harness codex` falha sem mudar nada |
| M-03 | cada programa ausente, e os três juntos: passo mostrado e nada mudado; uv ausente avisa antes |
| M-04 | conteúdo exato do plugin: um agente, só as skills do discoverer e o MCP com caminho completo; ordem dos comandos `claude`; hook com o nome novo bloqueia o form |
| M-05 | no PR, `.claude/` só tem `speckit-*`, e nenhum conteúdo é igual ao de um arquivo do `agent-kit` |
| M-06 | wheel real com arquivo mudado, ausente e a mais: `start` e retomada não abrem; o comando de `restore`, rodado em raiz temporária, conserta |
| M-07 | o plano traz `.specify/`, `factory.yml`, CI e `AGENTS.md` |
| M-08 | `claude` falso que grava `settings.json`: repetir, atualizar, desfazer byte a byte, manter edição posterior e `kill -9` em cada gravação |
| M-09 | cada pasta tem README com "O que é", "Onde fica" e "Quem muda" |

## 9. Riscos e prova real

| Risco | Tratamento |
|---|---|
| Atualizar com run ativo mistura código antigo na memória e kit novo | o guia pede para terminar ou cancelar o run antes |
| `evidence`, `research` e `architecture` passam a valer em todos os projetos da pessoa | medir com `claude plugin details factory`; se atrapalharem, deixar só `discovery` no discoverer |
| Uma tag pode ser movida | o commit fica gravado no script publicado; regra de proteção no GitHub |
| O dono do Mac pode trocar arquivo e `RECORD` | aceito pela spec |

**Só a instalação da pessoa vai provar:**

- `marketplace add` e `install` reais, e a leitura do plugin no lugar;
- o MCP conectado e o form abrindo pelo plugin;
- o nome do servidor que os hooks de `Elicitation` recebem;
- `settings.json` de volta ao original, inclusive quando é um link simbólico;
- a conversa carregar `agentic-factory:discovery` depois de `start_discovery`;
- os agentes abrirem só com `factory-agent`, com o plugin da conversa instalado;
- `curl`, `/dev/tty` e PATH em um terminal novo.

Até lá, M-01, M-04 e M-08 ficam como "testados com programas falsos".

### Referências

Lidas em 2026-12-12:

- Claude Code: [loading](https://code.claude.com/docs/en/plugins/loading.md), [cli-reference](https://code.claude.com/docs/en/plugins/cli-reference.md), [components](https://code.claude.com/docs/en/plugins/components.md), [manifest](https://code.claude.com/docs/en/plugins/manifest-reference.md), [marketplace](https://code.claude.com/docs/en/plugins/marketplace-reference.md), [MCP](https://code.claude.com/docs/en/mcp.md), [hooks](https://code.claude.com/docs/en/hooks.md), [subagents](https://code.claude.com/docs/en/sub-agents.md)
- uv: [CLI](https://docs.astral.sh/uv/reference/cli/), [tools](https://docs.astral.sh/uv/concepts/tools/), [release 0.11.32](https://api.github.com/repos/astral-sh/uv/releases/tags/0.11.32)

## 10. Adendo: pasta raiz e comando curto (M-02 e M-10 a M-13)

Substitui a seção 5 e, na 4, o comando que restaura. Vale sobre qualquer outra parte deste plano.

- O endereço curto serve só o `install.sh`, publicado por uma tag, com o commit fixado.
- O script confere o Mac, garante o `uv` e abre o instalador em pasta temporária.
- O Python faz as perguntas, mostra o resumo e só então instala, tudo na raiz escolhida.
- As listas usam setas, espaço e Enter, com a biblioteca padrão. Onde isso não funciona, a resposta é por número.
- A raiz é achada pela posição do programa. Trocar de raiz exige desfazer antes.
- A entrega da própria factory instala nessa mesma raiz, sem segunda cópia.

| Pergunta | Padrão |
|---|---|
| 1. Onde instalar? | `~/agentic-factory` |
| 2. Em quais harnesses? | Claude Code |
| 3. Guardar o histórico dos agentes em um painel local? | agora não |
| 4. Entrar no GitHub agora? Só aparece sem login | sim |
| Instalar? | sim |

Enter aceita o padrão. Ctrl-C e Ctrl-D cancelam em qualquer pergunta, e nada muda.

Antes do merge, a tag `v0.1.0-rc.1` publica a branch no mesmo endereço.

**Só a instalação real prova:** a publicação e o redirecionamento do Pages, o `update-shell` em um terminal novo, o login
do `gh` pelo navegador e o plugin conectado a partir da raiz nova.
