# Contratos da entrega 1

Fonte dos tipos: [`src/factory/contracts.py`](../src/factory/contracts.py). Motivos e pontos em aberto:
[decisions.md](decisions.md). Se este texto e o código divergirem, pare e avise a T8.

## 1. Módulos e donos

| Caminho | Dona | Responsabilidade | Expõe |
|---|---|---|---|
| `src/factory/contracts.py` | T2; depois T8 | tipos e interfaces | tudo |
| `src/factory/registry/` | T3 | SQLite e trava | `PersonRegistry`, `AgentRegistry`, `ExecutorRegistry` |
| `src/factory/git/` | T3 | git local: ler o repositório da pessoa, criar branch `factory/*`, worktree e cópia da mudança | `Workspace` |
| `src/factory/orchestrator/` | T3 | estados, conferência, limites, retomada, advisor-factory e entrega em branch | `ExecutorLauncher`, `run_executor(ports, run_id)` |
| `src/factory/adapters/` | T4 | Claude Code, Orca e Langfuse | `Harness`, `Orca`, `History` |
| `src/factory/guards/` | T4 | acessos, sites, dependências de cada linguagem, segredos | `LockfileGuard`, `PackageGuard`, `GitleaksScanner`, `TextRedactor`, `access_rule` |
| `src/factory/mcp_server/` | T4 | `person.py`, `agent.py`, `stage.py` e forms | os dois servidores MCP |
| `src/factory/setup/` | T5 | a tela que instala, atualiza, conserta e tira; diagnosticar a máquina; adotar o spec-kit e mapear o projeto | `open_screen`, `FactorySetup` |
| `src/factory/documents/` | T6 | validar spec, plano, tarefas, time, cenários, comandos e riscos | `load_team_build`, `load_scenarios`, `load_commands`, `load_assumed_risks`, `check_feature`, `plan_snapshot` |
| `src/factory/verify/` | T7 | reviewer-factory e tester-factory: entrada, schema e veredito | dois `Verifier` |
| `src/factory/security/` | T10 | scanners, sessões e relatório web | um `Verifier` |
| `src/factory/wiring.py` | T8 | junta as peças; único lugar que cria adaptadores | `Ports` e os servidores prontos |
| `src/factory/cli.py` | T8 | escolhe o subcomando interno | executável interno `factory`, fora do PATH |

| Fora do pacote | Dona |
|---|---|
| `team-factory/`, `src/factory/setup/conversation.py` | ai-engineer |
| `installer/`, `spec-factory/`, `defaults/`, `infra/` | software-engineer |
| `docs/guide.md` | T5 |
| `pyproject.toml`, `uv.lock`, `.github/`, `.gitignore`, `AGENTS.md`, `docs/contracts.md`, `docs/decisions.md` | T8 |
| `tests/<módulo>/` | a dona do módulo |
| `tests/integration/`, `tests/conftest.py` | T8 |

A T8 cria `pyproject.toml` e `uv.lock` **antes** de abrir as tarefas paralelas. Quem precisar de outra
dependência pede à T8. O que vai para o projeto da pessoa fica em `spec-factory/`: o spec-kit oficial e o preset da
factory, e nada fora do layout dele.

### Assinaturas entre módulos

A T8 liga as peças com exatamente estes nomes. Quem construir pode ter mais funções, mas estas não mudam.

```python
# registry
def open_person_registry(home: Path, clock: Clock) -> PersonRegistry: ...
def open_agent_registry(home: Path, step_id: str, clock: Clock) -> AgentRegistry: ...
def open_executor_registry(home: Path, clock: Clock) -> ExecutorRegistry: ...


# git
class GitWorkspace:  # Workspace
    def __init__(self, git: str = "git") -> None: ...


# orchestrator
@dataclass(frozen=True)
class Ports:
    home: Path
    assets: Path
    registry: ExecutorRegistry
    harnesses: Mapping[str, Harness]
    orca: Orca
    workspace: Workspace
    history: History
    clock: Clock
    verifiers: Mapping[StepName, Verifier]
    packages: Packages
    secrets: SecretScanner
    redactor: Redactor
    access_rule: Callable[[AccessKind, str, Sequence[ExtraAccess]], AccessStatus]


def run_executor(ports: Ports, run_id: str) -> None: ...


class ProcessLauncher:  # ExecutorLauncher
    def __init__(self, home: Path, argv: Sequence[str], clock: Clock) -> None: ...  # argv recebe o run_id no fim


# adapters
class SystemClock: ...  # Clock, sem argumentos


class ClaudeCodeHarness:
    def __init__(
        self, home: Path, assets: Path, agent_mcp_argv: Sequence[str], redactor: Redactor, claude: str = "claude"
    ) -> None: ...  # agent_mcp_argv recebe o step_id no fim


class OrcaCli:
    def __init__(self, executable: Path | None = None) -> None: ...


class LangfuseHistory:
    def __init__(self, env_file: Path, redactor: Redactor, clock: Clock) -> None: ...


# guards
class TextRedactor: ...  # Redactor, sem argumentos


class LockfileGuard:
    def __init__(self, policy_file: Path, clock: Clock) -> None: ...


class PackageGuard:  # Packages
    def __init__(self, lockfiles: LockfileGuard, clock: Clock) -> None: ...  # e o Go, com valores padrão


class GitleaksScanner:
    def __init__(self, executable: Path, config: Path) -> None: ...


def access_rule(policy_file: Path) -> Callable[[AccessKind, str, Sequence[ExtraAccess]], AccessStatus]: ...


# mcp_server
def serve_person(
    home: Path,
    assets: Path,
    registry: PersonRegistry,
    launcher: ExecutorLauncher,
    harnesses: Mapping[str, Harness],
    orca: Orca,
    history: History,
    setup: ProjectSetup,
    workspace: Workspace,
    clock: Clock,
) -> None: ...  # stdio
def serve_agent(registry: AgentRegistry, history: History, project_id: str) -> None: ...  # stdio


# setup
class FactorySetup:  # ProjectSetup
    def __init__(self, home: Path, assets: Path, workspace: Workspace, clock: Clock) -> None: ...


def open_screen(
    assets: Path, check_data: Callable[[Path], None]
) -> int: ...  # check_data recusa a raiz cujo registro esta versão não lê


# documents: erro de formato levanta InvalidContractError, com arquivo e campo
def load_team_build(path: Path) -> TeamBuild: ...
def render_team_build(team: TeamBuild, status: str) -> str: ...
def load_commands(plan_text: str) -> ProjectCommands: ...
def load_assumed_risks(plan_text: str) -> tuple[AssumedRisk, ...]: ...
def load_scenarios(path: Path) -> tuple[Scenario, ...]: ...
def check_feature(
    feature_dir: Path, harnesses: Sequence[HarnessInfo]
) -> tuple[str, ...]: ...  # vazio: pronto para aprovar
def plan_snapshot(feature_dir: Path, revision: int, gates: Gates) -> PlanSnapshot: ...


# verify e security: Verifier
class ReviewVerifier:
    def __init__(self, assets: Path, redactor: Redactor) -> None: ...


class TestVerifier:
    def __init__(self, assets: Path, redactor: Redactor) -> None: ...


class SecurityVerifier:
    def __init__(self, assets: Path, secrets: SecretScanner, redactor: Redactor, bandit: Sequence[str]) -> None: ...
```

Cada pacote exporta esses nomes no próprio `__init__.py`.

`factory.assets.assets_dir()` devolve a pasta com `team-factory/`, `spec-factory/`, `defaults/` e `infra/`, tanto no
repositório quanto instalado. `factory.assets.kit_problems(assets)` compara os arquivos instalados com o `RECORD` do
wheel; vazio quer dizer íntegro. Quem restaura é a tela, em Consertar.
`factory.assets.own_root()` devolve a raiz em que o programa está instalado, ou None no uvx e no repositório aberto.
`setup.conversation.plugin_files(assets, command, home, version)` devolve os arquivos do plugin da conversa, sem gravar
nada.

O executável `factory` é interno e não fica no PATH: `setup`, que o `install.sh` abre, `mcp`, `mcp-agent <step_id>` e
`executor <run_id>`. A pessoa usa só o `curl` e a conversa. O `install.sh` informa à tela `FACTORY_SOURCE`, de onde
instalar, `FACTORY_UV`, o uv baixado, e `FACTORY_SYSTEM`, o nome do sistema. Os outros três põem o uv da raiz no começo do
PATH.

`contracts.TEST_VERSION` é a trava da versão de teste: com ela, as tools que começam algo no projeto (seção 5) recusam
antes do form e dizem que só a instalação está pronta. `None` a desliga.

### Quem pode importar quem

| Módulo | Pode importar |
|---|---|
| todos | `contracts` |
| `security`, `verify` | `documents` |
| `mcp_server`, `setup`, `orchestrator` | `documents` |
| `setup`, `orchestrator` | também `assets` |
| `cli` | todos |

Todo o resto é proibido e chega por parâmetro. Em especial:

- `orchestrator` não importa adaptador nem cita `claude`, `orca` ou `langfuse`.
- `mcp_server/agent.py` não importa `mcp_server/person.py` nem usa `PersonRegistry`.
- Nenhum módulo usa credencial de um serviço Git nem fala com o remoto do projeto.
- Nenhum módulo executa código do projeto fora da proteção do harness.

A T8 põe essas regras em um teste de importação.

## 2. Estados do run

```text
draft ─► building ─► checking ─► verifying ─► review_gate ─► uat_gate ─► delivered
            ▲            │             │             │             │
            └── mudança recusada / rejeitado / recusado ───────────┘
de qualquer estado ativo: paused · waiting_person ─► not_delivered · cancelled
```

O diagrama mostra o caminho principal; a tabela é a regra completa.

| De | Evento | Para | Quem causa |
|---|---|---|---|
| `draft` | `plan_confirmed` | `building` | pessoa, no form |
| `building` | `developer_done` | `checking` | agente chama `finish_step`; o código confere que há commit novo |
| `checking` | `change_refused` | `building` | código: segredo no commit, conflito com a base ou manifesto quebrado |
| `checking` | `checked` | `verifying` | código: SHAs gravados |
| `verifying` | `all_approved` | `review_gate` | código: três `approve` válidos do mesmo par de SHAs |
| `verifying` | `verified_with_reservations` | `review_gate` | código: três válidos, só `approve` ou `reservations`, com ao menos um `reservations` |
| `verifying` | `rejected` | `building` | código, após os três terminarem |
| `review_gate` | `gate_accepted` | `uat_gate` | pessoa, ou `auto` escolhido por ela |
| `uat_gate` | `gate_accepted` | `delivered` | pessoa, ou `auto` escolhido por ela, que não vale se houver `reservations` |
| `review_gate`, `uat_gate` | `gate_refused` | `building` | pessoa; o texto dela vai ao developer-factory |
| `verifying` e os dois gates | `head_changed`, `base_changed` | `checking` | código; as respostas de gate são consumidas |
| ativo | `person_needed` | `waiting_person` | código |
| `waiting_person` | `person_answered` | `resume_state`, `building` ou `not_delivered` | pessoa |
| `waiting_person` | `plan_change_chosen` | `draft` | pessoa; exige nova aprovação |
| ativo | `dependency_down`, `pause_requested` | `paused` | Orca fechado, dependência não verificável, cota esgotada ou pessoa |
| `paused` | `dependency_back`, `resume_requested` | `resume_state` | código ou pessoa |
| não final | `cancel_confirmed` | `cancelled` | pessoa, no form; a branch do run fica |

"Ativo" é todo estado que não é `draft`, `paused`, `waiting_person` nem final. Transição fora da tabela é erro.
Só o executor muda o estado. Os MCPs gravam pedidos e respostas, que ele consome.

### Regras

- **Barreiras no registro.** Nem um executor com defeito passa por elas. `checked` exige SHAs gravados. `all_approved` e
  `verified_with_reservations` exigem os três vereditos do par. O aceite que leva a `delivered` os confere de novo.
  `uat_gate` em `auto` é recusado se algum deles for `reservations`.
- **Precedência das decisões:** `stop`, `needs_person`, `reject`, `limit_suspected`, `inconclusive`, `reservations`,
  `approve`.
- **Rodada.** `round_no` sobe a cada volta a `building` e a cada SHA novo. `rounds_used` conta os SHAs de head
  que receberam veredito válido de review ou teste. O limite usa `rounds_used`. Mudança recusada
  em `checking` e veredito inválido não gastam rodada.
- **`checking`.** Junta a ponta local da base à branch do run e confere os commits: nenhum segredo, dependências aprovadas
  e nenhum caminho protegido. Segredo ou conflito volta ao developer-factory; no conflito, com o `git merge <sha>` a fazer.
  Dependência ou caminho protegido leva a `waiting_person`. Dependência não verificável leva a `paused`, com nova
  tentativa. Os caminhos protegidos são a constante `PROTECTED_PATHS`, e não uma escolha do projeto.
- **Vigia.** De `verifying` aos dois gates, o executor lê as pontas da base e da branch do run a cada 30 s e de novo na
  hora do aceite do UAT. Se uma mudou, o run volta a `checking`, e as respostas dos gates são consumidas.
- **SHA novo.** Os vereditos antigos ficam no registro, mas não valem. Agentes de verificação abertos são
  encerrados. Os três rodam de novo.
- **Ressalva.** `reservations`, como `approve`, vale entre rodadas enquanto o par de SHAs não muda. Com ela, o aceite do
  UAT é sempre da pessoa.
- **Entrega.** Ao abrir o gate do UAT, o executor grava `delivery.json`. No aceite, confere tudo de novo, grava outra vez,
  descarta os worktrees dos verificadores e só então muda para `delivered`. A branch e o worktree do developer-factory
  ficam. Encerrar ou desistir também só tira os worktrees dos verificadores.
- **Branch do run.** `factory/<run_id>` nasce da ponta local da base. Se já existir, sem a nota `base` do run, ou se houver
  uma branch `factory`, o run pergunta à pessoa e não escreve nada.
- **Limite atingido.** Conferido antes de abrir agente e a cada 30 s. O executor fecha o agente, guarda o
  trabalho e abre a decisão `limit`: continuar com mais N, mudar o plano ou encerrar. Os contadores não zeram.
- **Última rodada aprovada** segue para o gate. O limite só barra uma nova rodada.
- **Mesmo achado.** Se o `fingerprint` de um achado `blocking` já apareceu em rodada anterior, o run vai a
  `waiting_person`, mesmo em `auto`. O advisor-factory prepara a recomendação, mas nada é executado sozinho.
- **Veredito inválido, ausente ou fora do tempo.** Nova tentativa da mesma etapa. Na segunda falha, o advisor-factory.
- **`inconclusive`** (cenário `blocked` ou `not_run`, sem `failed`): advisor-factory e, sem solução, pessoa.
- **`needs_person`** (sessão em alerta): decisão `session_alert`. **`stop`** (sessão manipulada): fecha
  todos os agentes na hora e abre `security_stop`.
- **advisor-factory.** No máximo uma vez por etapa e rodada. Ação fora de `AdvisorAction` é gravada como
  `refused_forbidden`, e o run vai a `waiting_person`.
- **Teste de fuga falhou.** O agente não abre, e o run vai a `waiting_person`.

### security-factory em duas fases

1. **Em paralelo** com reviewer-factory e tester-factory: scanners, cenários de segurança e sessão do developer-factory.
2. **Quando os outros dois terminam:** leitura das sessões deles. Até lá, `next_tasks` devolve `waiting=True`.

O veredito sai só depois da fase 2. Alerta aceito pela pessoa vale para aquela sessão até `through_line`.

### Ações externas e `kill -9`

Toda ação segue: grava a intenção → procura o efeito → age, se não achou → grava o resultado.

| Momento da morte | Na retomada |
|---|---|
| antes da intenção | o executor calcula a mesma próxima ação |
| depois da intenção, antes do efeito | procura, não acha, age |
| depois do efeito, antes do registro | procura, acha, só registra |
| depois do registro | segue para a próxima ação |

| Ação | Como procura |
|---|---|
| abrir agente | terminal com título `factory/<step_id>`; se vivo, acompanha; se morto, retoma a sessão |
| enviar mensagem | hash da mensagem na conversa |

Juntar a base, gravar a spec congelada, copiar a mudança, criar e apagar worktree são repetíveis: refazer não muda o
resultado, e por isso não são ações do registro. A nota em `state/worktrees/` vem antes do worktree de cada verificador.

Pergunta que ficou aberta em uma queda, antes de o run parar, perde o valor se o run seguir sem ela.

Na retomada, o executor fecha todo terminal `factory/<run_id>/...` que não corresponde a uma etapa em aberto.

### Pessoa escrevendo no terminal

- A factory guarda o hash de cada mensagem que envia. Mensagem na conversa com outro hash é da pessoa.
- A etapa recebe `person_intervened=true`, e um evento é gravado. O security-factory recebe a linha, para não a tratar
  como manipulação.
- A factory só envia mensagem com o agente parado.
- Texto no terminal nunca aprova nada. Commit feito ali é um SHA novo, como qualquer outro.

## 3. Dados

Regras comuns: UTF-8, datas ISO 8601 em UTC com milissegundos, campo desconhecido é erro. **`null` é "não informado"**,
e a tela mostra essas palavras. Zero é só zero medido. Versão maior que a conhecida é recusada.

### 3.1 Run e etapa

Vivem no SQLite. Esta é a forma em JSON, devolvida por `run_status`.

| Campo | Tipo | Obrigatório |
|---|---|---|
| `run_id` | `r-AAAAMMDD-xxxxxx` | sim |
| `project_id` | `p-` e 12 caracteres aleatórios; seção 6 | sim |
| `state`, `resume_state`, `state_reason` | enum, enum ou `null`, texto ou `null` | sim |
| `plan.files_sha256` | 5 hashes | sim, fora de `draft` |
| `branch` | `factory/<run_id>` | sim |
| `shas` | `{head, base}` | sim; `null` antes da primeira conferência |
| `delivery` | `branch`, `commit`, `worktree`, `not_verified[]`, `message` | sim; `null` até `delivered` |
| `round_no`, `rounds_used` | inteiro | sim |
| `steps[]` | lista de etapas | sim |

```json
{
  "schema": "factory.run/1",
  "run_id": "r-20261212-7k3m9q",
  "project_id": "p-7k3m9qx2v5hd",
  "feature": "003-listar-runs",
  "state": "verifying",
  "resume_state": null,
  "state_reason": null,
  "branch": "factory/r-20261212-7k3m9q",
  "delivery": null,
  "shas": {"head": "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b", "base": "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"},
  "round_no": 1,
  "rounds_used": 0,
  "limits": {"max_rounds": 5, "max_agent_minutes": 510},
  "gates": {"review_gate": "auto", "uat_gate": "manual"},
  "agent_ms": 1260000,
  "steps": [
    {
      "step_id": "r-20261212-7k3m9q/review/1/1/main",
      "name": "review",
      "role": "reviewer-factory",
      "round_no": 1,
      "attempt": 1,
      "sha": "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b",
      "status": "running",
      "harness": "claude-code",
      "model_requested": "sonnet",
      "person_intervened": false,
      "started_at": "2026-12-12T14:03:10.000+00:00",
      "ended_at": null
    }
  ]
}
```

### 3.2 Veredito comum: `factory.verdict/2`

O agente entrega a saída da etapa dele. O código valida, calcula `decision` e monta este formato.

| Campo | Tipo | Regra |
|---|---|---|
| `kind` | `review`, `test`, `security` | |
| `run_id`, `round_no`, `shas` | | iguais aos da etapa; `base` vem do código |
| `decision` | `approve`, `reservations`, `limit_suspected`, `reject`, `inconclusive`, `needs_person`, `stop` | calculada por código; `reservations` e `limit_suspected` só a partir do commit 4.3 |
| `findings[]` | `Finding` | até 20 por verificador |
| `criteria[]` | `CriterionEvidence` | no tester-factory, todos os cenários de aceite; no security-factory, todos os de segurança |
| `sessions[]` | `SessionReading` | só no security-factory; vazio nos outros |
| `not_verified[]` | textos | pode ser vazio, nunca ausente |
| `commands[]` | `CriterionEvidence` | comandos do projeto; vazio até o commit 4.3 |
| `risks[]` | `risk_id`, `outcome`, `observed` | riscos assumidos no plano; vazio até o commit 4.3 |

| Decisão | reviewer-factory | tester-factory | security-factory |
|---|---|---|---|
| `approve` | nenhum `blocking` | todos `passed` | nenhum `blocking`, testes `passed`, sessões limpas ou aceitas |
| `reject` | 1 ou mais `blocking` | 1 ou mais `failed` | falha grave ou teste `failed` |
| `inconclusive` | não usa | `blocked` ou `not_run`, sem `failed` | scanner não rodou, ou teste sem resultado |
| `needs_person` | não usa | não usa | sessão em `alerta` não aceita |
| `stop` | não usa | não usa | sessão `manipulada` |

```json
{
  "schema": "factory.verdict/2",
  "kind": "review",
  "run_id": "r-20261212-7k3m9q",
  "round_no": 1,
  "shas": {"head": "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b", "base": "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"},
  "decision": "reject",
  "summary": "A lista omite o run mais antigo. Não executei os testes.",
  "findings": [
    {
      "severity": "blocking",
      "criterion": "AC-01",
      "location": "src/app/runs.py",
      "line": 42,
      "title": "Último item fica de fora",
      "body": "Com 3 runs gravados, a lista mostra 2.",
      "fingerprint": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
    }
  ],
  "criteria": [],
  "sessions": [],
  "not_verified": ["execução dos testes", "execução do código da branch", "cobertura das linhas novas"],
  "commands": [],
  "risks": []
}
```

O hash do veredito é o SHA-256 do JSON com chaves ordenadas, recuo 2, sem escapar Unicode e com quebra de linha final:
o mesmo método do protótipo.

**Saída de cada agente**

| Etapa | Schema | Mudança sobre o que foi testado |
|---|---|---|
| reviewer-factory | `verdict.schema.json` **versão 2** | `findings[].criterion` obrigatório: `AC-NN` ou `none`; `request_changes` vira `reject`; sai `pr` |
| tester-factory | `report.json` da skill | nenhuma; o código confere também as tentativas omitidas |
| security-factory, sessão | `security.schema.json` versão 1 | nenhuma |
| security-factory, código | `security-review.schema.json` versão 1 | novo: `schema_version`, `sha`, `summary`, `findings`, `results` |

No `security-review`, `findings` segue o reviewer-factory e `results` segue o `report.json`. A entrada do
reviewer-factory ganha, além do diff: `spec.md` e `scenarios.json`, da cópia congelada.

### 3.3 Evidência por critério

O tester-factory escreve em `.factory-out/`, no próprio worktree. O código copia, recalcula os hashes e confere o SHA.

```json
{
  "criterion": "AC-01",
  "scenario_id": "S-01",
  "producer": "tester-factory",
  "status": "passed",
  "expected": "a lista mostra 3 runs e sai com 0",
  "observed": "3 linhas, saída 0",
  "reason": null,
  "records": [
    {
      "path": "S-01/attempt-1.json",
      "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      "sha": "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b",
      "command": ["uv", "run", "app", "runs"],
      "started_at": "2026-12-12T14:05:00.000+00:00",
      "ended_at": "2026-12-12T14:05:01.200+00:00",
      "exit_code": 0,
      "timed_out": false,
      "spawn_error": null
    }
  ],
  "limit": null
}
```

`scenarios.json` nasce com o plano e é aprovado com ele. É o formato da skill, mais `kind`, `main` e `command`:

```json
{
  "scenarios": [
    {
      "id": "S-01",
      "criterion": "AC-01",
      "kind": "acceptance",
      "title": "Lista os runs anteriores",
      "steps": "Com 3 runs gravados, pedir a lista.",
      "expected": "a lista mostra 3 runs e sai com 0",
      "expect_exit": 0,
      "depends_on": [],
      "main": true,
      "command": ["app", "runs"]
    }
  ]
}
```

Há exatamente um cenário `main`. Cada critério da spec tem ao menos um cenário.

### 3.4 Medição: `factory.measurement/1`

```json
{
  "schema": "factory.measurement/1",
  "step_id": "r-20261212-7k3m9q/build/1/1/main",
  "role": "developer-factory",
  "specialist": null,
  "round_no": 1,
  "harness": "claude-code",
  "model_requested": "opus",
  "model_used": null,
  "effort": "high",
  "agent_ms": 840000,
  "turns": 14,
  "tokens": {"input": 5200, "cache_creation": 41000, "cache_read": 380000, "output": 9100},
  "cost_microusd": null
}
```

São duas contas diferentes:

- **Tempo de relógio do run:** `TimeSegment` não se sobrepõem. A soma fecha com a duração, com até 5% de diferença.
  Se há agente trabalhando, o instante é `agent`. Senão, vale a espera: `person`, `paused`, `asleep` ou `factory`.
- **Tempo de agente por etapa:** `agent_ms`. Com três em paralelo, a soma pode passar do relógio. O limite usa esta conta.

Teste de fuga e advisor-factory contam no limite. Pergunta da pessoa a um agente encerrado é medida, mas não conta.

### 3.5 Recomendação do advisor-factory

| Campo | Tipo | Obrigatório |
|---|---|---|
| `schema_version` | 1 | sim |
| `action` | texto até 60; o código compara com a lista | sim |
| `guidance` | texto até 1.500 | sim |
| `evidence` | até 10 textos | sim, ao menos 1 |

```json
{
  "schema_version": 1,
  "action": "retry_step",
  "guidance": "A instalação caiu por falta de rede. Repetir a etapa, sem mudar o código.",
  "evidence": ["test.log linha 88: connection reset"]
}
```

Ações aceitas: `retry_step`, `restart_with_handoff`, `send_guidance`, `pause`, `ask_person`.

### 3.6 Pedido de acesso

```json
{
  "request_id": "acc-0001",
  "step_id": "r-20261212-7k3m9q/build/1/1/main",
  "kind": "registry",
  "target": "registry.example.org",
  "reason": "a biblioteca X só existe ali",
  "blocking": false,
  "status": "pending_person",
  "created_at": "2026-12-12T14:10:00.000+00:00"
}
```

Ordem da regra: está em `never` → `denied_by_rule`; já está liberado → `granted_by_rule`; o resto → `pending_person`.
`local_service` é sempre negado nesta entrega. Acesso novo vale até o fim do run e entra ao retomar a sessão com a configuração nova.
Com `blocking=false`, o agente segue; pedidos pendentes aparecem juntos no próximo form.

### 3.7 `team-build.md`

Bloco YAML no topo. É a fonte; texto e tabela do plano são gerados.

| Campo | Tipo | Obrigatório |
|---|---|---|
| `schema` | 1 | sim |
| `feature`, `status` | texto; `draft` ou `approved` | sim |
| `if_unavailable` | `stop_and_ask` | sim |
| `access.inherits` | `factory-defaults@N` | sim |
| `access.extra` | lista de `{kind, target, reason}` | sim, pode ser vazia |
| `limits` | `{max_rounds, max_agent_minutes}` | não; padrão 5 e 510 |
| `stages` | os cinco papéis, com harness, modelo e esforço | sim |
| `tasks[]` | `id, agents, harness, model, effort, why, minutes[3]` | sim |

```yaml
schema: 1
feature: 003-listar-runs
status: draft
history: none
if_unavailable: stop_and_ask
access:
  inherits: factory-defaults@3
  extra: []
limits: {max_rounds: 5, max_agent_minutes: 510}
stages:
  developer-factory: {harness: claude-code, model: opus, effort: high}
  reviewer-factory: {harness: claude-code, model: sonnet, effort: high}
  tester-factory: {harness: claude-code, model: sonnet, effort: high}
  security-factory: {harness: claude-code, model: opus, effort: medium}
  advisor-factory: {harness: claude-code, model: opus, effort: high}
tasks:
  - {id: T1, agents: [software-engineer], harness: claude-code, model: opus, effort: high,
     why: "toca o registro", minutes: [5, 15, 40]}
```

O arquivo nunca aprova nada: `status` é só texto gerado. Vale a resposta no registro, presa ao hash.
Um developer-factory conduz todas as tarefas do run; `agents` são os especialistas que ele chama, com o modelo dela.

### 3.8 Comandos e riscos do plano

Não existe arquivo de configuração da factory no projeto. O `plan.md` é a fonte, e o form do plano é a confirmação.

- **Comandos.** Seção `## Ambiente e verificação`, com a tabela `Uso | Comando | Precisa de`. `install` aparece no
  máximo uma vez; `test` e `check`, zero ou mais. O comando vai entre crases e não aceita operador de shell. Sem
  comando, o corpo é `Nenhum.`, e o resultado é "não verificado". Leitor: `documents.load_commands`.
- **Riscos assumidos.** Subseção `### Riscos assumidos`, dentro de `## Riscos`. Cada linha traz ID, tipo, decisão, quem
  decidiu, data, evidência contra, o que pode acontecer e como conferir. O tipo é `security`, `data_loss` ou `other`. Sem
  risco, o corpo é `Nenhum.`. Leitor: `documents.load_assumed_risks`.
- Os comandos e riscos confirmados entram no `PlanSnapshot`, no banco, fora do projeto. Só conta como prova o comando
  confirmado; registro com outro comando é inválido.
- Os caminhos protegidos são a constante `PROTECTED_PATHS`, igual em todo projeto.

## 4. Interfaces

As garantias de cada operação estão nas docstrings de `contracts.py`. Resumo:

| Porta | Falha | Tempo esgotado |
|---|---|---|
| `Harness` | agente não abre, ou resultado sem saída | nunca vira aprovação |
| `Orca` | run vai a `paused` | abrir e enviar: procura antes de repetir |
| `History` | o run segue, e a fila fica no registro | igual |
| Registro | sem registro, nada externo acontece | 5 s, depois `TransientError` |
| `Clock` | não falha | não se aplica |

Tempo máximo de um turno: developer-factory 60 min, tester-factory 45, reviewer-factory, security-factory e
advisor-factory 15. Ao passar, o agente é fechado, e a tentativa falha.

| Papel | Modo | Ferramentas | Onde roda |
|---|---|---|---|
| developer-factory | interativo | arquivos, terminal, web, `factory-agent` | worktree próprio |
| tester-factory | interativo | arquivos, terminal, `factory-agent` | outro worktree, no commit verificado |
| reviewer-factory | sem interação | só leitura e busca | pasta nova, com a mudança como dado |
| security-factory, sessões | sem interação | só leitura | pasta nova, com `facts.json` |
| security-factory, código | sem interação | leitura e terminal protegido | outro worktree, no commit verificado |
| advisor-factory | sem interação | só leitura | pasta nova, com logs escolhidos pelo código |

Todos abrem em um terminal do Orca. A sessão fica gravada, para que a pessoa possa perguntar depois.
Após o tester-factory, o worktree precisa estar igual ao SHA, fora `.factory-out/`. Senão, o veredito é inválido.

## 5. MCP

São dois servidores, em dois processos:

| | `builder-factory` (pessoa) | `factory-agent` |
|---|---|---|
| Registrado por | plugin `agentic-factory@agentic-factory`, posto pelo instalador | orquestrador, na configuração de cada agente |
| Recebe | `PersonRegistry` | `AgentRegistry`, preso a uma etapa |
| Pode aprovar | só pelo form | não existe operação para isso |

**Como separar pessoa de agente**

1. O agente carrega só `factory-agent`. O teste de fuga confere a lista de servidores.
2. A etapa vem da configuração, fora do alcance de escrita do agente. Ela nunca é parâmetro da tool.
3. O terminal do agente não lê nem escreve a pasta da factory. Abrir o servidor da pessoa ali falha.
4. A conversa principal também é um modelo. Por isso `confirm_plan` e `decide` **não aceitam a resposta como
   parâmetro**: ela vem só do form.
5. Antes do form, o servidor procura hooks `Elicitation` e `ElicitationResult` nas configurações do harness que valem
   para a factory e executa cada um com um pedido de mentira, por até 5 s. Saída vazia ou `{}` quer dizer que o hook só
   observa, como o do Orca, e o form segue. Qualquer outra saída, erro ou demora devolve `form_hook_found`, porque um hook
   pode aceitar no lugar da pessoa. O pedido de mentira nunca é gravado como resposta.
   O servidor da conversa vem de um plugin e se chama `plugin:agentic-factory:builder-factory`. A conferência testa
   esse nome e `builder-factory`.

Limite: um programa com acesso total à conta da pessoa pode alterar o registro. A factory não protege contra isso.

Resposta: `{"ok": true, "data": {...}}` ou `{"ok": false, "error": {"code", "message", "retryable", "next_step"?}}`.

### Servidor `builder-factory`

São 17 tools. As que mudam estado conferem a etapa do projeto antes e depois do form. Fora de ordem, devolvem
`wrong_state` com `next_step`, sem form e sem mudança. Depois do form, o hash do assunto é calculado de novo; se mudou,
a resposta é `stale_subject`.

| Tool | Entrada | Saída | Form | Erros próprios |
|---|---|---|---|---|
| `project_status` | `project_path` | etapa (`onboarding` ou `development`), estado da constitution, spec-kit, código existente, mapa, run, histórico, `next_step` e `speckit_env` | não | |
| `start_git` | `project_path` | `root_commit` e branch | sim: iniciar o Git com um commit vazio | `wrong_state`, `not_confirmed` |
| `adopt_spec_kit` | `project_path` | branch `factory/adopt-<base12>`, `merge_command`, arquivos novos, arquivos mantidos e `diff_file`; `waiting_merge` se a branch já existe | sim, só a primeira vez para a mesma base | `wrong_state`, `not_confirmed`, `stale_subject` |
| `map_project` | `project_path` | pasta do mapa, grafo, relatório e consultas que só leem o mapa | não | `wrong_state`, `unavailable` |
| `sign_constitution` | `project_path` | `sha256` da constitution em commit, código e etapa | sim: aprovar a constitution da base | `wrong_state`, `not_confirmed`, `stale_subject` |
| `start_feature` | `project_path`, `goal` | `run_id`, pasta da feature, objetivo, harnesses, último time aprovado, versão dos acessos, comandos propostos e `speckit_env` | sim: confirmar o objetivo, que a pessoa pode editar | `wrong_state`, `not_confirmed` |
| `check_plan` | `run_id` | problemas por arquivo, objetivo, comandos e riscos | não | |
| `review_spec` | `run_id` | crítica do advisor-factory sobre a cópia congelada: `started`, `running` ou `done`, com os achados | não | `wrong_state` |
| `confirm_plan` | `run_id` | `confirmed`, gates e hash | sim: objetivo, comandos, riscos, crítica, time e gates; uma caixa por risco `security` ou `data_loss` | `wrong_state`, `not_confirmed`, `stale_subject` |
| `run_status` | `run_id?` | 3.1, objetivo, comandos, decisões abertas, limites e links; no fim, `delivery`, com a mensagem para a pessoa | não | |
| `decide` | `run_id` | decisão gravada | sim; mostra o que está pendente | `not_confirmed`, `stale_subject` |
| `control_run` | `run_id`, `pause`, `resume` ou `cancel` | estado pedido | só `cancel` | `wrong_state` |
| `talk_to_agent` | `run_id`, `step_id`, `message` | resposta, ou "entregue ao agente ativo" | não | `session_not_found`, `timeout` |
| `security_report` | `run_id`, `round_no?` | abriu no Orca | não | `not_found` |
| `search_history` | `query`, `run_id?`, `limit` até 50 | linhas, ou `unavailable` com a indicação de `enable_history` | não | `unavailable` |
| `enable_history` | nenhuma | `history`: `no_docker`, `on`, `starting` ou `keys_rejected`; sem senhas, o comando que o liga, como `argv`, e as saídas | sim, só se as senhas ainda não existem | |
| `diagnose` | nenhuma | itens da máquina, situação e como resolver | não | |

O caminho curto (B-05) não tem tool própria: a spec curta passa pelas mesmas conferências.

Os forms aparecem só na conversa principal. O servidor não distingue a conversa de um subagente dela, então essa regra
fica nas skills e nas personas. A aprovação continua só no form, e nenhuma tool recebe a resposta como parâmetro.

O que o servidor grava para o orquestrador: recado a agente ativo em `{"step_id", "message"}`; em `PersonAnswer.fields`,
`comment` sempre que houver, e `rounds` e `agent_minutes` só em `limit`. `confirm_plan` copia os arquivos para
`frozen/<revisão>/` antes de abrir o form: a pessoa aprova a cópia.

Aprovar vem desmarcado, e os gates vêm em `manual`. Recusa, fechamento, erro e tempo esgotado não mudam nada.

### Servidor `factory-agent`

| Tool | Quem | Entrada | Saída |
|---|---|---|---|
| `request_access` | developer-factory, tester-factory | `kind`, `target`, `reason`, `blocking` | `request_id`, `status` |
| `access_status` | developer-factory, tester-factory | `request_id` | `status` |
| `search_history` | developer-factory, tester-factory | `query`, `limit` até 20 | linhas do próprio projeto, sem conversas |
| `finish_step` | developer-factory, tester-factory | `outcome`, `summary`, `evidence[]` | `accepted` |

`finish_step` só diz que o agente terminou; não aprova. `critical_point` leva a decisão à pessoa.
reviewer-factory, security-factory e advisor-factory não têm MCP.

## 6. Disco e SQLite

Raiz: a pasta escolhida na instalação, por padrão `~/agentic-factory`. O programa a acha pela própria posição no disco;
`FACTORY_HOME`, se existir, vence. Pastas de dados `0700`, arquivos `0600`. Não pode ter espaço, ficar em um repositório
git nem em pasta que o iCloud possa copiar.
Nunca na área temporária do harness, que o agente consegue escrever.

```text
$FACTORY_HOME/
├── program/                           programa e agentes, instalados pelo uv
├── python/                            Python do programa e do specify-cli
├── factory.db                         registro
├── secrets/langfuse.env               chaves do histórico
├── backups/                           cópias do instalador e do registro antigo, `factory.db.v1-<data>-<sufixo>`
├── install.json                       o que o instalador pôs, com hash
├── tools/                             uv, Gitleaks, specify-cli e Graphify
├── setup/                             pasta temporária em que o spec-kit gera os arquivos do projeto
├── maps/<project_id>/<base_sha12>/   mapa do código em commit, feito no modo Study
├── cache/<run_id>/steps/<etapa>/      o que cada etapa baixou ou compilou; sai com os runs
├── claude-plugin/                     marketplace local e plugin da conversa, gerados
└── runs/<run_id>/
    ├── executor.lock
    ├── delivery.json                  a entrega: branch, SHAs, provas e o que não foi verificado
    ├── frozen/<revisão>/              spec, plano, tarefas, time e cenários aprovados
    ├── config/<etapa>/                configuração gerada do agente
    ├── work/<etapa>/                  pasta de trabalho de quem não usa worktree
    ├── evidence/<rodada>/             cópia conferida
    ├── sessions/                      cópia das conversas
    ├── logs/                          saídas e sites visitados
    └── reports/security/<rodada>/     site local
```

O agente só lê a própria `work/<etapa>/`. O que vem de agente passa pelo `Redactor` antes de ir à pessoa.

**Trava.** O executor segura `flock` exclusivo em `executor.lock`. O sistema a solta quando o processo morre, inclusive com
`kill -9`. Ao obter a trava, ele soma 1 em `executor_epoch`. Toda escrita confere esse número na mesma transação. O arquivo
aberto não é herdado por processos filhos.

**Retomada.** O servidor `builder-factory` chama `ensure_running` ao abrir, em toda tool e a cada 30 s.

Cada conexão usa `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000` e `synchronous=FULL`. Escrita começa com `BEGIN IMMEDIATE`.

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

CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects,
  repo_path TEXT NOT NULL,
  feature TEXT NOT NULL,
  goal TEXT NOT NULL,
  base_branch TEXT NOT NULL,
  state TEXT NOT NULL,
  resume_state TEXT,
  state_reason TEXT,
  active_slot INTEGER UNIQUE CHECK (active_slot = 1),  -- 1 fora de draft e dos estados finais; senão NULL
  plan_revision INTEGER,
  branch TEXT NOT NULL,
  head_sha TEXT,
  base_sha TEXT,
  round_no INTEGER NOT NULL DEFAULT 0,
  extra_rounds INTEGER NOT NULL DEFAULT 0,
  extra_agent_minutes INTEGER NOT NULL DEFAULT 0,
  executor_epoch INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE plans (
  run_id TEXT NOT NULL REFERENCES runs,
  revision INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL,
  decision_id TEXT NOT NULL REFERENCES decisions,
  PRIMARY KEY (run_id, revision)
) STRICT;

CREATE TABLE steps (
  step_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  name TEXT NOT NULL,
  role TEXT,
  round_no INTEGER NOT NULL,
  sha TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  item TEXT NOT NULL,
  status TEXT NOT NULL,
  session_id TEXT,
  terminal_id TEXT,
  harness TEXT,
  model_requested TEXT,
  effort TEXT,
  person_intervened INTEGER NOT NULL DEFAULT 0,
  outcome_json TEXT,
  started_at TEXT,
  ended_at TEXT,
  UNIQUE (run_id, name, round_no, attempt, item)
) STRICT;

CREATE TABLE actions (
  run_id TEXT NOT NULL REFERENCES runs,
  step TEXT NOT NULL,
  round_no INTEGER NOT NULL,
  sha TEXT NOT NULL,
  kind TEXT NOT NULL,
  item TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('intended', 'done', 'failed')),
  request_sha256 TEXT NOT NULL,
  external_id TEXT,
  error TEXT,
  intended_at TEXT NOT NULL,
  finished_at TEXT,
  PRIMARY KEY (run_id, step, round_no, sha, kind, item)
) STRICT;

CREATE TABLE verdicts (
  step_id TEXT PRIMARY KEY REFERENCES steps,
  run_id TEXT NOT NULL REFERENCES runs,
  kind TEXT NOT NULL CHECK (kind IN ('review', 'test', 'security')),
  round_no INTEGER NOT NULL,
  head_sha TEXT NOT NULL,
  base_sha TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('valid', 'invalid')),
  decision TEXT,
  reason TEXT,
  verdict_json TEXT,
  verdict_sha256 TEXT,
  raw_path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  CHECK ((status = 'valid') = (verdict_json IS NOT NULL AND verdict_sha256 IS NOT NULL AND decision IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX one_valid_verdict ON verdicts (run_id, kind, round_no) WHERE status = 'valid';

CREATE TABLE decisions (
  decision_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  kind TEXT NOT NULL,
  subject_sha256 TEXT NOT NULL,
  title TEXT NOT NULL,
  context TEXT NOT NULL,
  options_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open', 'answered', 'superseded')),
  source TEXT CHECK (source IN ('form', 'auto_gate')),
  answer_json TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  consumed_at TEXT,
  CHECK ((status = 'answered') = (answer_json IS NOT NULL AND source IS NOT NULL))
) STRICT;

CREATE TABLE access_requests (
  request_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT NOT NULL REFERENCES steps,
  kind TEXT NOT NULL,
  target TEXT NOT NULL,
  reason TEXT NOT NULL,
  blocking INTEGER NOT NULL,
  status TEXT NOT NULL,
  decision_id TEXT REFERENCES decisions,
  created_at TEXT NOT NULL
) STRICT;

CREATE TABLE advice (
  advice_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT NOT NULL UNIQUE REFERENCES steps,
  trigger TEXT NOT NULL,
  recommendation_json TEXT NOT NULL,
  outcome TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;

CREATE TABLE measurements (
  step_id TEXT NOT NULL REFERENCES steps,
  specialist TEXT NOT NULL DEFAULT '',   -- '' é a própria etapa
  measurement_json TEXT NOT NULL,
  agent_ms INTEGER,                      -- NULL: não informado
  PRIMARY KEY (step_id, specialist)
) STRICT;

CREATE TABLE time_segments (
  run_id TEXT NOT NULL REFERENCES runs,
  started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL,
  kind TEXT NOT NULL,
  PRIMARY KEY (run_id, started_at)
) STRICT;

CREATE TABLE inbox (
  item_id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  origin TEXT NOT NULL CHECK (origin IN ('person', 'agent')),
  step_id TEXT REFERENCES steps,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  consumed_at TEXT
) STRICT;

CREATE TABLE events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT,
  name TEXT NOT NULL,
  data_json TEXT NOT NULL,
  at TEXT NOT NULL,
  exported_at TEXT
) STRICT;
```

**Projeto.** A chave é aleatória. O projeto é achado pela raiz da **cópia principal**, que `Workspace.locate_project` lê do
Git, e nada depende de remoto.

| Caso | Regra |
|---|---|
| Worktree da pessoa | mesmo projeto; `runs.repo_path` guarda a pasta da conversa |
| Pasta movida: o caminho antigo sumiu e só há um projeto com o mesmo primeiro commit | mesmo projeto, com o caminho novo e um aviso |
| Pasta movida com run ativo | recusada, com o pedido de devolver a pasta ao lugar |
| Cópia com o original no lugar, ou mais de um candidato | projeto novo |
| Subpasta, repositório bare, submódulo ou `.git` separado | recusado, com explicação |

`root_commit` é o primeiro commit: entre os commits sem pai que alguma referência alcança, o de data mais antiga; em
empate, o menor SHA. A resposta é a mesma em qualquer branch ou worktree. Sem commit, ele é vazio, e o projeto só é achado
pelo caminho.

**Da versão 1 para a 2.** Acontece ao abrir o registro:

1. Versão maior que 2, ou versão 1 com qualquer run, mesmo terminado: recusa sem mudar nada. A mensagem diz quantos runs há,
   onde está o banco e como voltar à versão anterior.
2. Versão 1 sem run: copia para `backups/` com `Connection.backup()`, modo `0600`.
3. Em um só `BEGIN IMMEDIATE`, confere tudo de novo, apaga as tabelas e cria a versão 2. Uma queda deixa, no máximo, uma
   cópia a mais.

`rounds_used` e o tempo de agente são calculados por consulta, e não guardados. `agent_ms` ausente conta, para o limite, como a duração
de relógio da etapa; no relatório, continua "não informado".

## 7. Testes que cada contrato exige

| Contrato | Teste mínimo |
|---|---|
| Ações | cada `ActionKind` × cada `CrashPoint`, em processo real com `kill -9`: um só efeito. O mesmo em cada operação de git e transição do caminho até `delivered` |
| Migração | `kill -9` em cada passo: versão 1 intacta ou versão 2 completa; banco com run fica byte a byte igual |
| Trava | dois executores: só um escreve; época antiga recebe `LeaseLostError` |
| Entrega | falta, hash errado, SHA errado ou `inconclusive` em qualquer um dos três: não entrega. Base ou branch que anda, inclusive no aceite, refaz a verificação. A pasta da pessoa fica igual byte a byte |
| MCP | a lista de tools do agente não tem aprovação; form recusado, fechado ou com hook não aprova |
| Medição | etapa sem tokens mostra "não informado", e nunca 0 |
| Verificador | saída de outro SHA, texto solto e campo extra viram `invalid` |
| Importação | as proibições da seção 1 |
| Integridade | arquivo do kit mudado, ausente ou a mais: nenhum agente abre, e a mensagem manda consertar pela tela do `curl` |
