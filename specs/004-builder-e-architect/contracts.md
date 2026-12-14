# Contratos das etapas 2 a 6

Status: aprovado para construção · 2026-12-14 · [spec](spec.md) · [plano](plan.md)

Três ideias sustentam o desenho:

1. **A entrega já nasce no lugar.** O worktree pertence ao repositório da pessoa, então a branch `factory/<run>` já
   existe lá. Não há publicação.
2. **Limite do ambiente só vale se estiver no plano aprovado ou na resposta da pessoa em form.** O agente não escolhe
   esse rótulo, e o texto de uma saída não absolve falha.
3. **Falta de prova tem veredito próprio, `reservations`.** Ele não é aprovação nem reprovação, e obriga o aceite manual.

Marcas: 🟢 lido no código ou medido; 🟡 hipótese, com teste marcado; 🔴 desconhecido. O resto é decisão. As linhas de código
citadas são as do commit `bc956e1`. Os logs `proof1*` são da etapa 0 e não estão no repositório.

## 1. `contracts.py`

### Sai

| Grupo | Itens |
|---|---|
| Constantes | `REQUIRED_CHECK`, `FACTORY_CONFIG_SCHEMA` |
| `RunState` | `PUBLISHING`, `MERGING`, `DELIVERING` |
| `RunEvent` | `CI_PASSED`, `CI_FAILED`, `MERGED`, `SMOKE_PASSED`, `SMOKE_FAILED` |
| `StepName` | `PUBLISH`, `MERGE`, `DELIVER` |
| `ActionKind` | tudo, menos `AGENT_START` e `AGENT_MESSAGE` |
| Outros enums | `AgentRole.DEPLOYER`, `DecisionKind.DELIVERY_FAILED`, `TimeKind.GITHUB`, `CiState`, `MergeOutcome` |
| Tipos | `PullRequest`, `ExternalCheck`, `CiResult`, `CoverageReport`, `GitHub`, `DeliveryConfig`, `FactoryConfig`, `PreparationPlan`, `PreparationResult`, `CommandResult`, `CommandRunner` |
| Campos | `Run.pr`, `Verdict.pr`, `VerificationContext.coverage` |

### Muda

| Item | Novo contrato |
|---|---|
| Versões | `REGISTRY_SCHEMA = 2`; `VERDICT_SCHEMA = "factory.verdict/2"` |
| Enums | `RunState.CHECKING`; `StepName.CHECK`; `RunEvent.CHECKED` e `VERIFIED_WITH_RESERVATIONS`; `ScenarioKind.COMMAND`; `DependencyStatus.NOT_COVERED`; `DecisionKind.ENVIRONMENT_LIMIT`; `Decision.RESERVATIONS` e `LIMIT_SUSPECTED` |
| `Run` | + `goal: str`, `base_branch: str`; `project_id` vira opaco (`p-…`) |
| `PlanSnapshot` | + `goal`, `base_branch`, `commands: ProjectCommands`, `risks: tuple[AssumedRisk, ...]`, `constitution_sha256`; `files_sha256` cobre todos os arquivos da feature |
| `Scenario` | `command` obrigatório em aceite; + `needs: tuple[LimitKind, ...] = ()`; `main` passa a ser o cenário que a pessoa repete no UAT |
| `EvidenceRecord` | + `spawn_error: str \| None` (o gravador já escreve, `record_scenario.py:184`) |
| `CriterionEvidence` | `producer: AgentRole \| None` (`None` = código); + `limit: Limit \| None` |
| `Verdict` | + `commands: tuple[CriterionEvidence, ...]`, `risks: tuple[RiskResult, ...]` |
| `VerificationContext` | + `commands: tuple[Scenario, ...]`, `risks`, `limits: tuple[LimitKind, ...]`, `accepted_limits: tuple[str, ...]`, `reservations: tuple[str, ...]`, `toolchain` |
| `AgentTask` | + `toolchain: Toolchain \| None = None`; atualizar também `task_from` (`folder.py:76-94`) |
| `AgentOutcome` | + `shell_runs: tuple[ShellRun, ...]` |
| `HarnessInfo` | + `limits: tuple[LimitKind, ...]`; hoje `(LOCAL_PORT,)` |
| `TeamBuild.stages` | cinco papéis |
| `ExecutorRegistry` | `set_shas(lease, shas) -> Run` |
| `PersonRegistry` | `create_draft(project_id, repo_path, feature, goal, base_branch)` |

### Entra

Todas as classes são `@dataclass(frozen=True, slots=True)`.

```python
class ProjectStage(StrEnum):      ONBOARDING = "onboarding"; DEVELOPMENT = "development"
class ConstitutionState(StrEnum): MISSING="missing"; TEMPLATE="template"; WAITING="waiting"; CHANGED="changed"; APPROVED="approved"
class RiskKind(StrEnum):          SECURITY="security"; DATA_LOSS="data_loss"; OTHER="other"
class RiskOutcome(StrEnum):       HAPPENED="happened"; NOT_HAPPENED="not_happened"; NOT_VERIFIED="not_verified"
class LimitKind(StrEnum):         LOCAL_PORT="local_port"; PACKAGES="packages"; PROGRAM="program"
class FetchStatus(StrEnum):       READY="ready"; OFFLINE="offline"; REFUSED="refused"

class Project:         project_id: str; path: Path; root_commit: str
                       constitution_sha256: str | None; constitution_approved_at: datetime | None
class ProjectStatus:   project: Project | None; stage: ProjectStage; constitution: ConstitutionState
                       spec_kit: bool; existing_code: bool; base_branch: str | None
                       uncommitted: bool; next_step: str

class ProjectCommand:  argv: tuple[str, ...]; needs: tuple[LimitKind, ...] = ()
class ProjectCommands: install: ProjectCommand | None
                       test: tuple[ProjectCommand, ...]      # () = não há: "não verificado"
                       checks: tuple[ProjectCommand, ...]
                       programs: tuple[str, ...]             # só nomes, sem "/"
class Limit:           kind: LimitKind; detail: str          # só código cria

class AssumedRisk:     id: str                               # R-NN
                       kind: RiskKind; decision: str; decided_by: str; decided_on: date
                       evidence_against: str; impact: str; how_to_check: str
class RiskResult:      risk_id: str; outcome: RiskOutcome; observed: str

class Toolchain:       programs: tuple[str, ...]; env: Mapping[str, str]
                       deps: tuple[Path, ...]                # só leitura para o agente
                       cache: Path                           # escrita só desta etapa
class ShellRun:        command: str; output: str; failed: bool   # lido da conversa, sem segredos
class FetchResult:     status: FetchStatus; deps: Path | None; manifest_sha256: str; log: str

class Delivery:        branch: str; shas: ShaPair; worktree: Path
                       commands: tuple[CriterionEvidence, ...]; criteria: tuple[CriterionEvidence, ...]
                       risks: tuple[RiskResult, ...]; dependencies: DependencyReport | None
                       not_verified: tuple[str, ...]
class AdoptionPlan:    project_path: Path; base_branch: str; base_sha: str; branch: str
                       files: Mapping[str, bytes]; different: Mapping[str, str]   # caminho -> diff

# PersonRegistry, acréscimos
def save_project(self, path: Path, root_commit: str) -> Project: ...
def approve_constitution(self, project_id: str, sha256: str, client_name: str) -> Project: ...
def last_commands(self, project_id: str) -> ProjectCommands | None: ...
```

### Regras dos contratos

- **Comandos viram cenários por código:** `CMD-install`, `CMD-test-N` e `CMD-check-N`. `scenarios.json` não pode usar esses prefixos, `ENV-`, nem o kind `command`.
- **Comandos ficam só em `plans.snapshot_json`.** O último plano aprovado serve de proposta para o próximo.
- **Objetivo:** um form o confirma, e só depois `create_draft` roda. Ele entra na instrução de todo agente e só muda em `draft`.
- **Riscos:** subseção `### Riscos assumidos` dentro de `## Riscos` no `plan.md`, lida por `documents.load_assumed_risks`. O form tem uma confirmação por risco `SECURITY` ou `DATA_LOSS`. `_approve_plan` também recusa se faltar alguma.
- **Entrega:** `runs/<id>/delivery.json`, escrito pelo executor antes do UAT e lido pelo MCP. Não há tabela nova.
- **Caminhos protegidos viram constante:** `.github/**`, `.specify/**`, `.claude/**`, `.mcp.json`, `AGENTS.md`, `CLAUDE.md`.

---

## 2. Estados e transições

| De | Evento | Para | Condição |
|---|---|---|---|
| `draft` | `plan_confirmed` | `building` | resposta em form |
| `building` | `developer_done` | `checking` | há commit novo |
| `checking` | `change_refused` | `building` | segredo, conflito com a base ou manifesto quebrado |
| `checking` | `checked` | `verifying` | SHAs gravados |
| `verifying` | `all_approved` | `review_gate` | três `approve` do mesmo par |
| `verifying` | `verified_with_reservations` | `review_gate` | três válidos, só `approve` ou `reservations`, com ao menos um `reservations` |
| `verifying` | `rejected` | `building` | os três terminaram |
| `review_gate` | `gate_accepted` | `uat_gate` | form ou `auto` |
| `uat_gate` | `gate_accepted` | `delivered` | os três vereditos ainda valem para o par |
| os dois gates | `gate_refused` | `building` | texto vai ao developer |
| `verifying`, gates | `head_changed`, `base_changed` | `checking` | consome as respostas de gate |
| ativo | `person_needed` | `waiting_person` | |
| ativo | `dependency_down`, `pause_requested` | `paused` | |
| `paused` | `dependency_back`, `resume_requested` | `resume_state` | |
| `waiting_person` | `person_answered` | `resume_state`, `building` ou `not_delivered` | |
| `waiting_person` | `plan_change_chosen` | `draft` | exige nova aprovação |
| não final | `cancel_confirmed` | `cancelled` | |

**Precedência em `combine`:** `stop` > `needs_person` > `reject` > `limit_suspected` > `inconclusive` > `reservations` > `approve`.

**Barreiras no registro, e não só no executor:**
- `_check_evidence` confere os três vereditos em `all_approved`, em `verified_with_reservations` e no aceite do UAT.
- `auto_gate` recusa `uat_gate` se algum veredito do par for `reservations`.
- `Verify._valid` (`verify.py:160`) passa a preservar `reservations` entre rodadas, como faz com `approve`.

| Situação | O que acontece |
|---|---|
| `kill -9` em `checking` | Repetir é seguro: `merge_base_into` desfaz sobra de merge. A etapa `CHECK`, com `item = base[:12]`, marca a conferência feita. |
| `kill -9` no aceite do UAT | Relê branch e base, grava `delivery.json`, descarta worktrees auxiliares e só então faz a transição. Tudo é repetível, e a resposta só é consumida na transição. |
| Base andou (B-24) | Compara a ponta local a cada 30 s e de novo no aceite. Junta no worktree, gera SHA novo e verifica tudo outra vez. |
| Base apagada ou renomeada | Pergunta `unforeseen`. |
| Conflito com a base | Volta ao developer com `git merge <sha>`. |
| Commit de fora na branch | `head_changed`. |
| Limite de rodadas ou tempo | Regra atual, sem mudança. Cada junção de base pode gastar rodada. |
| Desistência | `cancelled` ou `not_delivered`. A branch fica; só os auxiliares saem. |

---

## 3. Banco versão 2

```sql
PRAGMA user_version = 2;

CREATE TABLE projects (
  project_id TEXT PRIMARY KEY,
  path TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- raiz da cópia principal
  root_commit TEXT NOT NULL,
  constitution_sha256 TEXT,
  constitution_client TEXT,
  constitution_approved_at TEXT,
  created_at TEXT NOT NULL,
  CHECK ((constitution_sha256 IS NULL) = (constitution_approved_at IS NULL))
) STRICT;

-- runs: sai "pr"; mudam ou entram estas colunas
--   project_id  TEXT NOT NULL REFERENCES projects,
--   goal        TEXT NOT NULL,
--   base_branch TEXT NOT NULL,
```

As outras tabelas ficam iguais. 🟢 `decisions.kind` e `verdicts.decision` não têm `CHECK`, então os valores novos cabem (`schema.py:84`, `:97`).

### Migração

🟢 Hoje um banco versão 1 passaria sem migração (`database.py:43-48`).

1. Versão 1 e `runs` vazio: copiar com `sqlite3.Connection.backup()` para `backups/factory.db.v1-<data>`, modo 0600. Essa API copia certo mesmo com WAL.
2. Abrir `BEGIN IMMEDIATE`, conferir de novo a versão e a contagem, apagar as tabelas e criar a versão 2. Uma queda deixa só uma cópia a mais.
3. Qualquer linha em `runs`, mesmo de run terminado: `PermanentError` com quantidade, caminho do banco e como voltar à versão anterior. Nada muda.
4. Versão maior que 2: recusar, como hoje.

O instalador faz a mesma conferência antes de trocar o programa, na etapa 8.

### Chave do projeto

`project_id` é aleatório. O projeto é achado pelo caminho real da **cópia principal**, que é a pasta acima do diretório Git comum.

| Caso | Regra |
|---|---|
| Worktree da pessoa | Mesmo projeto. `runs.repo_path` guarda a pasta da conversa. |
| Sem remoto | Nada depende de remoto. |
| Pasta movida | Se o caminho antigo sumiu, há um só candidato com o mesmo `root_commit` e nenhum run ativo: atualiza o caminho e avisa. |
| Pasta movida com run ativo | Pede para devolver a pasta ao lugar. |
| Cópia, com o original ainda lá | Projeto novo. |
| Repositório bare, submódulo ou `.git` separado | Recusado com explicação. |
| Subpasta do projeto | Recusada, dizendo qual é a raiz. |

---

## 4. Git local

Estenda `Workspace`; não crie outra porta. O pacote `github/` vira `git/`, com `workspace`, `safe_git` e `process`.

```python
def branch_head(self, repo: Path, branch: str) -> str | None: ...
def current_branch(self, repo: Path) -> str | None: ...                     # None: HEAD solto
def snapshot(self, repo: Path, shas: ShaPair, out_dir: Path) -> Sequence[str]: ...
def commit_files(self, repo: Path, parent: str, files: Mapping[str, bytes],
                 branch: str, message: str) -> str: ...                      # só cria; nunca move branch existente
def start_repository(self, path: Path, message: str) -> str: ...             # init + commit de árvore vazia
def discard_worktree(self, repo: Path, worktree: Path, branch: str) -> None: ...   # só factory/<run>-…
```

- `snapshot` reaproveita `cli.py:138-171` e `mirror.py:80-83`.
- `commit_files` usa índice temporário (`GIT_INDEX_FILE`) e `update-ref` com valor antigo vazio.
- `start_repository` usa `commit-tree`, nunca `git commit`. Assim não leva arquivo que já esteja no índice.

### Garantias na pasta da pessoa

| Item | Garantia |
|---|---|
| Pasta, índice e `HEAD` | Só leitura. Acrescente `GIT_OPTIONAL_LOCKS=0` a `clean_env` (`safe_git.py:80-90`), porque `git status` pode regravar o índice. |
| Branch base | Nunca é escrita. |
| Escrita permitida | Objetos e `refs/heads/factory/*`. |
| Proibido no código | `checkout`, `switch`, `reset`, `stash`, `clean` e `push`. |
| Escrita do developer | Hoje alcança o `.git` comum quase inteiro (`claude_config.py:217-219`). Restrinja a: pasta do próprio worktree, `objects`, `refs/heads/factory` e `logs/refs/heads/factory`. 🟡 Testar commit e merge assim. |

### Branch `factory/<run>`

| Caso | Regra |
|---|---|
| Ainda não existe | Grava a nota "nome livre" e o Orca cria a branch no SHA da base. |
| Existe, com a nota | É retomada: segue com o mesmo worktree. |
| Existe, sem a nota | Pergunta à pessoa. Nunca reescreve. |
| Existe uma branch chamada `factory` | Recusa no início: o Git não aceita as duas. |
| Aberta em outro worktree | É o caso normal, no Orca. `git merge factory/<run>` funciona; `git switch` é recusado até fechar o worktree. A mensagem de entrega diz isso. |

`delivered` só confirma que `branch_head == shas.head`.

---

## 5. Etapa do projeto (B-01)

"Constitution aprovada" exige três fatos juntos:

1. `.specify/memory/constitution.md` é arquivo comum, sem link.
2. Não há marcador do template. Tire os comentários HTML e procure `\[[A-Z][A-Z0-9_]*\]`.
3. O SHA-256 é igual ao aprovado em form, gravado em `projects`.

| Estado | Fato | Etapa |
|---|---|---|
| `missing` | arquivo não existe | `onboarding` |
| `template` | ainda tem marcador | `onboarding` |
| `waiting` | preenchida, nunca aprovada | `onboarding` |
| `changed` | hash diferente do aprovado | `onboarding` |
| `approved` | os três fatos | `development` |

🟢 O spec-kit cria esse arquivo a partir do template quando ele falta (`command_init.py:218-259`). Por isso existência não prova nada.

- **Mudou depois da aprovação:** vira `changed`, mostra que o conteúdo é outro e pede nova aprovação. Run em andamento segue com o plano aprovado.
- **Developer mudou o arquivo:** para em caminho protegido.
- **Antes de `confirm_plan`:** a branch base precisa ter o mesmo conteúdo já em commit.
- **Outro clone ou outro Mac:** precisa aprovar de novo.

---

## A. Dependências em qualquer linguagem

O ponto de extensão é **uma linha de tabela por gerenciador**, em `guards/packages.py`. O executor e os verificadores não conhecem linguagem.

```python
class PackageManager:
    program: str                  # "uv", "go"
    install: tuple[str, ...]      # prefixo aceito do comando confirmado
    manifest: tuple[str, ...]     # arquivos da raiz que definem as dependências
    fetched_by_code: bool         # True: o código baixa fora do sandbox
    rules: bool                   # True: idade, licença e falhas conhecidas são conferidas

class Packages(Protocol):         # substitui DependencyGuard e reaproveita LockfileGuard
    def limits(self, commands: ProjectCommands, root_files: Sequence[str]) -> tuple[Limit, ...]: ...
    def check(self, program: str, files: Mapping[str, bytes], base: Mapping[str, bytes]) -> DependencyReport: ...
    def fetch(self, program: str, files: Mapping[str, bytes], store: Path) -> FetchResult: ...
    def toolchain(self, programs: Sequence[str], deps: Path | None, cache: Path, online: bool) -> Toolchain: ...
```

| `program` | `install` | `manifest` | Quem baixa | `rules` |
|---|---|---|---|---|
| `uv` | `uv sync …` | `pyproject.toml`, `uv.lock` | agente, no sandbox, como hoje | sim |
| `go` | exatamente `go mod download` | `go.mod`, `go.sum` | código, fora do sandbox | não: `NOT_COVERED` |
| outros | — | — | ninguém | limite `PACKAGES` |

**Como o código baixa no Go:**
- Copia só `go.mod` e `go.sum` do commit para uma pasta vazia. Nenhum código do projeto vai junto.
- Roda com ambiente montado do zero: `GOPROXY=https://proxy.golang.org`, `GOVCS=*:off`, `GOTOOLCHAIN=local`, `GOENV=off`, `GOFLAGS=-modcacherw`, `HOME` temporária e tempo máximo.
- `GOTOOLCHAIN=local` impede que o `go.mod` faça baixar e executar outro Go.
- `go.sum` alterado pelo download conta como `REFUSED`.
- O form avisa que nomes de módulos vão para `proxy.golang.org` e `sum.golang.org`. Isso importa se houver módulo privado.

**Quando roda:** antes de abrir o developer, com a base; e em `checking`, se o manifesto mudou.

| Resultado | Na base | Em `checking` |
|---|---|---|
| `OFFLINE` (o servidor não responde) | `paused`, volta sozinho | `paused`, volta sozinho |
| `REFUSED` | pergunta à pessoa: tentar, mudar o plano ou encerrar | `change_refused`, com o log |

**Outras linguagens:** o comando de instalar nunca roda fora do sandbox.
- `check_plan` marca `PACKAGES` em todos os comandos e mostra no form: "não será verificado: a factory ainda não prepara dependências com `npm`".
- Projeto sem dependência externa, com `install = None`, roda normalmente em qualquer linguagem.
- Se há manifesto conhecido e `install` está vazio, `check_plan` pede o comando.

**Dependência nova no Go:** com `GOPROXY=off`, o developer não consegue adicionar (`proof1c-prefetch.log:29-31`). Ele pede o acesso `registry`, que já existe e passa pela pessoa. Com o aceite, só ele recebe `online=True`: proxy oficial, `SSL_CERT_FILE` e cache de módulos próprio. Os verificadores sempre usam o que o código baixou do commit.

**Só a raiz nesta versão.** Manifesto em subpasta e `go.work` aparecem como limite `PACKAGES`.

## B. Caches, ambiente e programas

```text
FACTORY_HOME/cache/<run>/
  deps/go/<sha256 do manifesto>/   código escreve; agentes só leem; ".ok" é gravado por último
  steps/<etapa>/                   escrita só daquela etapa
```

- **Um cache por etapa.** O Go guarda resultado de teste no cache. Compartilhá-lo deixaria o developer influenciar o tester.
- **Queda no meio:** sem `.ok`, a pasta é apagada e baixada de novo.
- **Limpeza:** `cache/<run>` sai quando o run termina. Inclua `cache` em `_KNOWN` (`setup/state.py:16`).
- **Sandbox:** troque `safe_path(home)` em `deny_write` pela lista fixa de itens de `_KNOWN`, menos `cache`. O resto continua fechado, porque só `allowWrite` abre escrita. 🟡 O teste de fuga deve provar: raiz fechada, `deps` só leitura e cache de outra etapa fechado.

| Linha | Ambiente do agente |
|---|---|
| `uv` | `UV_CACHE_DIR={cache}/uv` (hoje fica no worktree) e `UV_PYTHON_PREFERENCE` como hoje |
| `go` | `GOCACHE={cache}/go-build`, `GOPATH={cache}/go`, `GOMODCACHE={deps}`, `GOPROXY=off`, `GOENV=off`, `GOTOOLCHAIN=local`, `GOTELEMETRY=off` |

**Programas.** `base_env(programs)` soma ao `PATH` a pasta de cada programa confirmado:
- O conjunto é o `argv[0]` dos comandos mais `programs`. Este campo serve para casos como `make`, que chama `go`.
- `check_plan` recusa shell, `gh`, `ssh`, `docker`, `orca`, `claude`, `sudo`, `security` e `osascript`.
- Programa ausente, ou instalado em `/Users` ou `/Volumes`, vira limite `PROGRAM`: o sandbox nega a leitura dessas pastas.
- Comandos não carregam variáveis de ambiente. Só a tabela define ambiente.

## C. Defeito, limite do ambiente e não rodou

**1. Quem decide é o código, nesta ordem:**

| Caso | Prova | Status | Veredito | Destino |
|---|---|---|---|---|
| Limite conhecido | `needs` no plano aprovado e limite ainda ativo | `blocked` + `limit`, sem rodar | `reservations` | segue, com UAT manual |
| Passou | todos os registros com a saída esperada | `passed` | `approve` | segue |
| **Falhou por defeito** | saída errada, tempo esgotado ou `spawn_error`, sem sinal de ambiente | `failed` | `reject` | developer |
| **Possível limite** | falhou e a saída tem sinal de ambiente, sem `needs` no plano | `blocked`, sem `limit` | `limit_suspected` | **pessoa decide** |
| **Não rodou: comando** | nenhum registro | — | inválido | nova tentativa, advisor, pessoa |
| **Não rodou: aceite** | nenhum registro, com motivo | `not_run` ou `blocked` | `inconclusive` | advisor, pessoa |

O rótulo do agente não entra na conta. Se ele escrever `blocked` e houver registro com saída errada, vale a tabela.

**2. O sinal só encaminha à pessoa; nunca absolve.** A lista começa com `operation not permitted`, `lookup disabled by GOPROXY=off` e `not on the allow list`. Esse texto pode ser forjado por um teste, e um comando pode misturar porta bloqueada com defeito real. Por isso o form mostra o trecho da saída e oferece:

| Opção | Efeito |
|---|---|
| é limite do ambiente | vale só para este cenário e este SHA; o verificador roda de novo e sai `reservations` |
| é defeito | `building`, com a saída |
| mudar o plano | permite separar o comando em dois |
| encerrar | `not_delivered` |

**Separar é o caminho recomendado.** O architect propõe, por exemplo, `go test -skip TestServer ./...` e `go test -run TestServer ./...` com `needs: local_port`. O primeiro continua sendo prova completa.

**3. Prova de que o comando rodou (B-19).** Cada registro precisa casar com um `ShellRun` da conversa:
- o comando é só o gravador, sem operador de shell;
- o trecho após `--` é igual ao confirmado;
- a saída do gravador traz o mesmo `attempt` e `exit_code`.

A conversa é escrita pelo harness, fora do alcance de escrita do agente. `check_plan` recusa comando que o `Redactor` alteraria, para a comparação ser exata.

**4. Onde fica:** a função pura `documents/outcome.py` serve a `verify` e `security`, sem mudar a regra de importação. Porta local só é liberada quando o adaptador deixar de informar `LOCAL_PORT`; nada mais muda.

**5. Riscos assumidos e dependências:** risco `happened` ou `not_verified`, e dependência `NOT_COVERED`, também levam a `reservations`.

---

## 6. Ordem dos commits

Regra: somar, trocar, apagar. `contracts.py` tem um só dono e nunca é editado em paralelo.

| Commit | Conteúdo | Arquivos principais |
|---|---|---|
| 2.1 | Tipos, estados e eventos novos, ao lado dos antigos | `contracts.py`, `registry/transitions.py` |
| 2.2 | Banco v2, migração e projeto; `goal` recebe a ideia até a etapa 6 | `registry/*`, `docs/contracts.md`, `mcp_server/*`, `tests/registry/*`, `orchestrator/fakes.py` |
| 3.1 | Pacote `git/` com testes de git real | `git/*`, `tests/git/*` |
| 3.2 | `pr` opcional nos verificadores e schemas | `verify/*`, `security/*` e testes |
| 3.3 | `setup` grava a branch local, sem a porta GitHub | `setup/prepare.py`, `setup/checks.py`, `tests/setup/*` |
| 3.4 | Troca do fluxo: `checking.py`, `gates.py`, `delivered` | `orchestrator/*`, `wiring.py`, `tests/orchestrator/*`, `tests/integration/*` |
| 3.5 | Apaga GitHub, `deliver`, `runner`, deployer, estados antigos e `pr` | os mesmos, mais `contracts.py` |
| 4.1 | Tabela de pacotes, `fetch` e `limits` | `guards/packages.py`, `tests/guards/*` |
| 4.2 | `Toolchain`, caches, programas, `.git` restrito e `ShellRun` | `adapters/*`, `isolation_probe.sh`, `folder.py`, `setup/state.py` |
| 4.3 | Classificação, B-19, `reservations` e congelamento de todos os arquivos | `documents/*`, `verify/*`, `security/*`, `registry/executor.py`, `decide.py` |
| 4.4 | Ligação no executor, com ciclo real em Python e Go | `orchestrator/*`, `wiring.py`, `tests/integration/*` |
| 5a | Preset e templates | `spec-factory/**`, `tests/documents/test_templates.py` |
| 5b | Adoção no layout oficial; apaga `project-kit/`, `FactoryConfig` e `factory.yml` | `setup/*`, `documents/config.py`, `tests/setup/*` |
| 6 | Etapa, objetivo, comandos, riscos e forms | `mcp_server/*`, `tests/mcp_server/*` |

🟢 `tests/registry/test_schema.py:16-20` exige que o SQL de `docs/contracts.md` seja igual ao do código. Por isso os dois mudam juntos em 2.2.

**Pode andar em paralelo:**

| Juntos | Condição |
|---|---|
| 3.1 e 3.2 | sem arquivo em comum |
| 4.1 e 4.2 | depois de 2.1 |
| 5a com 4.1 a 4.4 | 5a não toca `src/` |

5b espera 4.4. A etapa 6 espera 4.4 e 5b. Todo o resto é em sequência. O skill `acceptance-testing` lê `factory.yml` (`SKILL.md:43`) e deve mudar junto com 4.3, pelo ai-engineer.

---

## 7. Contradições e limites da spec 004

Nenhuma impede a construção. A coluna da direita é a leitura que adotei.

| Ponto | Evidência | Leitura adotada |
|---|---|---|
| Adoção por branch (B-16) e base intocada (B-23) | `spec.md:86`, `:112` | O "sim" cria a branch; a pessoa a integra. Até lá as skills `speckit-*` não existem na pasta. |
| Projeto que já tem spec-kit (B-16) | `setup/prepare.py:218-220` | O preset não substitui os arquivos dele, e `check_plan` pode falhar. Mostrar a diferença e deixar a pessoa decidir. |
| Só comando confirmado é prova (B-19) | `contracts.py:483`, `scenarios.py:61-67` | Exigir comando em todo cenário de aceite. |
| "Não verificado" (B-21) | `tester.py:125-130`, `registry/executor.py:198-201` | O código atual trava a entrega. `reservations` resolve. |
| Documentos opcionais (B-14) | `preset.yml:43`, `documents/snapshot.py:12` | O preset os proíbe e só cinco são congelados. Corrigir em 4.3 e 5a. |
| Índice e base intocados (B-23) | `claude_config.py:217-219` | Restringir a escrita do developer. |
| Porta GitHub sai na etapa 3 | `setup/prepare.py:61-64`, `:168-200` | O preparo ainda a usa. Antecipado para 3.3. |
| Cliente não provado não aprova (B-27) | `forms.py:49` | Hoje cliente com "codex" no nome pula a conferência. Retirar na etapa 6. |

---

## Ainda não provado

| Item | Quando testar | Se falhar |
|---|---|---|
| 🟡 Commit e merge com `.git` restrito | 4.2 | liberar o caminho exato que faltar, nunca o `.git` inteiro |
| 🟡 Cache dentro da `FACTORY_HOME` com a nova lista | 4.2 | pôr os caches ao lado do worktree |
| 🟡 `go mod download` sem argumentos extras, com as opções por ambiente | 4.1 | o teste da etapa 0 usou `-mod=readonly` na linha de comando |
| 🟡 Go e uv dentro do Claude Code real | 4.4 | a prova da etapa 0 é por aproximação |
| 🔴 Comando do Orca para remover worktree fora dos testes | 3.1 | 🟢 `tests/adapters/test_real.py:292` usa `worktree rm --force`; falta no adaptador |
| 🔴 Merge da pessoa com rascunho igual, não rastreado, em `specs/` | 3.4 | orientar na mensagem de entrega; há cópia em `frozen/` |
| 🔴 Se o banco real desta máquina tem run | etapa 8 | a recusa já explica o que fazer |

**Graphify:** nenhum contrato depende dele. O mapa pode usar `project_id` como pasta, fora do projeto.
