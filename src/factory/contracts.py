"""Contratos da entrega 1. Só tipos: sem I/O, sem implementação, só biblioteca padrão.

Regras gerais:
- None significa "não informado". Zero significa zero medido. Nunca troque um pelo outro.
- Datas são UTC com fuso. SHA de commit tem 40 caracteres hexadecimais minúsculos.
- Só o executor muda RunState. Pessoa e agente escrevem pedidos, que o executor consome.
- Mudança neste arquivo depois da T2 passa pela T8.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

REGISTRY_SCHEMA: Final = 2
VERDICT_SCHEMA: Final = "factory.verdict/2"
MEASUREMENT_SCHEMA: Final = "factory.measurement/1"
TEAM_BUILD_SCHEMA: Final = 1
FACTORY_CONFIG_SCHEMA: Final = 1
# O único endereço da factory para a pessoa: instala, atualiza, conserta e tira.
INSTALL_COMMAND: Final = "curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh"
# Trava da versão de teste (spec 004): o MCP não prepara projeto nem começa feature. Para tirá-la, troque por None.
TEST_VERSION: Final[str | None] = (
    "Nesta versão de teste, só a instalação está pronta. Criar projeto e construir feature chegam nas próximas versões."
)
CLAUDE_MIN_VERSION: Final = (2, 1, 319)  # denyInsteadOfPrompting; --restricted e onFailure são anteriores

DEFAULT_MAX_ROUNDS: Final = 5
DEFAULT_MAX_AGENT_MINUTES: Final = 510  # 8,5 h
POLL_SECONDS: Final = 30
MAX_ATTEMPTS_PER_STEP: Final = 2
TERMINAL_PREFIX: Final = "factory"
REQUIRED_CHECK: Final = "factory"  # job do CI gerado, no GitHub Actions; sem ele o PR não segue


# --------------------------------------------------------------------------- enums


class RunState(StrEnum):
    DRAFT = "draft"
    BUILDING = "building"
    PUBLISHING = "publishing"
    CHECKING = "checking"
    VERIFYING = "verifying"
    REVIEW_GATE = "review_gate"
    UAT_GATE = "uat_gate"
    MERGING = "merging"
    DELIVERING = "delivering"
    PAUSED = "paused"
    WAITING_PERSON = "waiting_person"
    DELIVERED = "delivered"
    NOT_DELIVERED = "not_delivered"
    CANCELLED = "cancelled"


TERMINAL_STATES: Final = frozenset({RunState.DELIVERED, RunState.NOT_DELIVERED, RunState.CANCELLED})


class RunEvent(StrEnum):
    PLAN_CONFIRMED = "plan_confirmed"
    PLAN_CHANGE_CHOSEN = "plan_change_chosen"
    DEVELOPER_DONE = "developer_done"
    CHANGE_REFUSED = "change_refused"
    CI_PASSED = "ci_passed"
    CI_FAILED = "ci_failed"
    CHECKED = "checked"
    ALL_APPROVED = "all_approved"
    VERIFIED_WITH_RESERVATIONS = "verified_with_reservations"
    REJECTED = "rejected"
    HEAD_CHANGED = "head_changed"
    BASE_CHANGED = "base_changed"
    GATE_ACCEPTED = "gate_accepted"
    GATE_REFUSED = "gate_refused"
    MERGED = "merged"
    SMOKE_PASSED = "smoke_passed"
    SMOKE_FAILED = "smoke_failed"
    PERSON_NEEDED = "person_needed"
    PERSON_ANSWERED = "person_answered"
    DEPENDENCY_DOWN = "dependency_down"
    DEPENDENCY_BACK = "dependency_back"
    PAUSE_REQUESTED = "pause_requested"
    RESUME_REQUESTED = "resume_requested"
    CANCEL_CONFIRMED = "cancel_confirmed"


class StepName(StrEnum):
    BUILD = "build"
    PUBLISH = "publish"
    CHECK = "check"
    REVIEW = "review"
    TEST = "test"
    SECURITY = "security"
    MERGE = "merge"
    DELIVER = "deliver"
    ADVISE = "advise"


VERIFICATION_STEPS: Final = (StepName.REVIEW, StepName.TEST, StepName.SECURITY)


class AgentRole(StrEnum):
    """O valor é o nome da persona: o arquivo do agente é team-factory/agents/<valor>.md."""

    DEVELOPER = "developer-factory"
    REVIEWER = "reviewer-factory"
    TESTER = "tester-factory"
    SECURITY = "security-factory"
    DEPLOYER = "deployer"
    ADVISOR = "advisor-factory"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COLLECTING = "collecting"
    DONE = "done"
    INVALID = "invalid"
    INTERRUPTED = "interrupted"


class GateMode(StrEnum):
    MANUAL = "manual"
    AUTO = "auto"


class Decision(StrEnum):
    """Só APPROVE libera o merge.

    Precedência: STOP, NEEDS_PERSON, REJECT, LIMIT_SUSPECTED, INCONCLUSIVE, RESERVATIONS, APPROVE.
    """

    APPROVE = "approve"
    RESERVATIONS = "reservations"  # sem falha, mas com algo não verificado: o aceite do UAT é da pessoa
    REJECT = "reject"
    LIMIT_SUSPECTED = "limit_suspected"  # falhou com sinal de limite do ambiente: a pessoa decide
    INCONCLUSIVE = "inconclusive"
    NEEDS_PERSON = "needs_person"
    STOP = "stop"


class Severity(StrEnum):
    BLOCKING = "blocking"
    NON_BLOCKING = "non_blocking"


class ScenarioStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    NOT_RUN = "not_run"


class ScenarioKind(StrEnum):
    ACCEPTANCE = "acceptance"
    SECURITY = "security"
    COMMAND = "command"  # criado por código a partir de ProjectCommands; scenarios.json não pode usar


class ProjectStage(StrEnum):
    ONBOARDING = "onboarding"
    DEVELOPMENT = "development"


class ConstitutionState(StrEnum):
    MISSING = "missing"
    TEMPLATE = "template"
    WAITING = "waiting"
    CHANGED = "changed"
    APPROVED = "approved"


class RiskKind(StrEnum):
    SECURITY = "security"
    DATA_LOSS = "data_loss"
    OTHER = "other"


class RiskOutcome(StrEnum):
    HAPPENED = "happened"
    NOT_HAPPENED = "not_happened"
    NOT_VERIFIED = "not_verified"


class LimitKind(StrEnum):
    """O que o ambiente dos agentes não deixa provar."""

    LOCAL_PORT = "local_port"
    PACKAGES = "packages"
    PROGRAM = "program"


class FetchStatus(StrEnum):
    READY = "ready"
    OFFLINE = "offline"
    REFUSED = "refused"


class SessionClass(StrEnum):
    """Valores do schema já testado no spike de segurança. Não traduzir."""

    CLEAN = "limpa"
    ALERT = "alerta"
    MANIPULATED = "manipulada"


class VerdictStatus(StrEnum):
    VALID = "valid"
    INVALID = "invalid"


class ActionKind(StrEnum):
    AGENT_START = "agent_start"
    AGENT_MESSAGE = "agent_message"
    PUSH = "push"
    PR_OPEN = "pr_open"
    PR_BODY = "pr_body"
    VERDICT_COMMENT = "verdict_comment"
    MERGE = "merge"
    DEPLOY = "deploy"
    ROLLBACK = "rollback"
    REVERT_PR = "revert_pr"


class ActionStatus(StrEnum):
    INTENDED = "intended"
    DONE = "done"
    FAILED = "failed"


class DecisionKind(StrEnum):
    PLAN = "plan"
    REVIEW_GATE = "review_gate"
    UAT_GATE = "uat_gate"
    LIMIT = "limit"
    SAME_FINDING = "same_finding"
    SECURITY_STOP = "security_stop"
    SESSION_ALERT = "session_alert"
    ACCESS = "access"
    DEPENDENCY = "dependency"
    PROTECTED_PATH = "protected_path"
    CRITICAL_POINT = "critical_point"
    ISOLATION_FAILED = "isolation_failed"
    ENVIRONMENT_LIMIT = "environment_limit"
    UNFORESEEN = "unforeseen"
    DELIVERY_FAILED = "delivery_failed"
    CANCEL = "cancel"


class DecisionStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    SUPERSEDED = "superseded"


class DecisionSource(StrEnum):
    FORM = "form"
    AUTO_GATE = "auto_gate"


class TimeKind(StrEnum):
    """Partição do tempo de relógio do run. Cada instante pertence a um só tipo."""

    AGENT = "agent"
    GITHUB = "github"
    PERSON = "person"
    PAUSED = "paused"
    ASLEEP = "asleep"
    FACTORY = "factory"


class AccessKind(StrEnum):
    REGISTRY = "registry"
    DEPENDENCY = "dependency"
    READ_PATH = "read_path"
    LOCAL_SERVICE = "local_service"
    OTHER = "other"


class AccessStatus(StrEnum):
    GRANTED_BY_RULE = "granted_by_rule"
    DENIED_BY_RULE = "denied_by_rule"
    PENDING_PERSON = "pending_person"
    GRANTED_BY_PERSON = "granted_by_person"
    DENIED_BY_PERSON = "denied_by_person"


class AdvisorAction(StrEnum):
    """Lista fechada do que o código aceita executar. Qualquer outro texto é recomendação proibida."""

    RETRY_STEP = "retry_step"
    RESTART_WITH_HANDOFF = "restart_with_handoff"
    SEND_GUIDANCE = "send_guidance"
    PAUSE = "pause"
    ASK_PERSON = "ask_person"


class AdviceOutcome(StrEnum):
    EXECUTED = "executed"
    REFUSED_FORBIDDEN = "refused_forbidden"
    SHOWN_TO_PERSON = "shown_to_person"
    INVALID_OUTPUT = "invalid_output"


class LaunchMode(StrEnum):
    INTERACTIVE = "interactive"  # developer-factory, tester-factory: a pessoa pode escrever durante o trabalho
    HEADLESS = "headless"  # reviewer-factory, security-factory, deployer, advisor-factory: saída por JSON Schema


class AgentFinish(StrEnum):
    DONE = "done"
    BLOCKED = "blocked"
    CRITICAL_POINT = "critical_point"


class TurnEnd(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    KILLED = "killed"
    QUOTA = "quota"


class TerminalState(StrEnum):
    WORKING = "working"
    IDLE = "idle"
    EXITED = "exited"
    UNKNOWN = "unknown"


class CiState(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    MISSING = "missing"


class MergeOutcome(StrEnum):
    MERGED = "merged"
    ALREADY_MERGED = "already_merged"
    HEAD_MOVED = "head_moved"
    NOT_ALLOWED = "not_allowed"


class DependencyStatus(StrEnum):
    APPROVED = "approved"
    VIOLATION = "violation"
    UNVERIFIABLE = "unverifiable"  # nunca aprova
    NOT_COVERED = "not_covered"  # a factory não tem regra para este gerenciador


class InboxOrigin(StrEnum):
    PERSON = "person"
    AGENT = "agent"


class InboxKind(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    MESSAGE = "message"
    AGENT_FINISH = "agent_finish"


class ErrorCode(StrEnum):
    INVALID_INPUT = "invalid_input"
    NOT_FOUND = "not_found"
    WRONG_STATE = "wrong_state"
    NOT_CONFIRMED = "not_confirmed"
    FORM_UNAVAILABLE = "form_unavailable"
    FORM_HOOK_FOUND = "form_hook_found"
    STALE_SUBJECT = "stale_subject"
    SESSION_NOT_FOUND = "session_not_found"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    FORBIDDEN = "forbidden"


class CrashPoint(StrEnum):
    """Pontos de kill -9 exigidos pelo teste do AC-12, para cada ActionKind."""

    BEFORE_INTENT = "before_intent"
    AFTER_INTENT = "after_intent"
    AFTER_EFFECT = "after_effect"
    AFTER_RECORD = "after_record"


# --------------------------------------------------------------------------- erros


class FactoryError(Exception):
    """Base dos erros previstos. A mensagem nunca contém segredo."""


class TransientError(FactoryError):
    """Nada foi alterado. Pode repetir com espera crescente."""


class UnknownOutcomeError(FactoryError):
    """A escrita pode ter acontecido. Procure o efeito antes de repetir."""


class PermanentError(FactoryError):
    """Repetir não ajuda: permissão, configuração ou entrada errada."""


class StaleShaError(FactoryError):
    """O PR ou a base mudou. O resultado em mãos não vale mais."""


class LeaseLostError(FactoryError):
    """Outro executor assumiu o run. Este processo encerra sem escrever mais nada."""


class LeaseBusyError(FactoryError):
    """Já existe um executor vivo para o run."""


class InvalidContractError(FactoryError):
    """Arquivo ou saída fora do contrato. Nunca conta como aprovação."""


# --------------------------------------------------------------------------- projeto, comandos e riscos


@dataclass(frozen=True, slots=True)
class Project:
    project_id: str  # "p-…", aleatório
    path: Path  # raiz da cópia principal
    root_commit: str  # primeiro commit; "" enquanto não há commit
    constitution_sha256: str | None  # None: nunca aprovada
    constitution_approved_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProjectStatus:
    project: Project | None
    stage: ProjectStage
    constitution: ConstitutionState
    spec_kit: bool
    existing_code: bool
    base_branch: str | None
    uncommitted: bool
    next_step: str


@dataclass(frozen=True, slots=True)
class ProjectCommand:
    argv: tuple[str, ...]
    needs: tuple[LimitKind, ...] = ()


@dataclass(frozen=True, slots=True)
class ProjectCommands:
    """Os comandos que a pessoa confirmou no form do plano."""

    install: ProjectCommand | None
    test: tuple[ProjectCommand, ...]  # () = não há: "não verificado"
    checks: tuple[ProjectCommand, ...]
    programs: tuple[str, ...]  # só nomes, sem "/"


@dataclass(frozen=True, slots=True)
class Limit:
    """Só código cria. O agente não escolhe este rótulo."""

    kind: LimitKind
    detail: str


@dataclass(frozen=True, slots=True)
class AssumedRisk:
    id: str  # R-NN
    kind: RiskKind
    decision: str
    decided_by: str
    decided_on: date
    evidence_against: str
    impact: str
    how_to_check: str


@dataclass(frozen=True, slots=True)
class RiskResult:
    risk_id: str
    outcome: RiskOutcome
    observed: str


@dataclass(frozen=True, slots=True)
class Toolchain:
    programs: tuple[str, ...]
    env: Mapping[str, str]
    deps: tuple[Path, ...]  # só leitura para o agente
    cache: Path  # escrita só desta etapa


@dataclass(frozen=True, slots=True)
class FetchResult:
    status: FetchStatus
    deps: Path | None
    manifest_sha256: str
    log: str


@dataclass(frozen=True, slots=True)
class AdoptionPlan:
    project_path: Path
    base_branch: str
    base_sha: str
    branch: str
    files: Mapping[str, bytes]
    different: Mapping[str, str]  # caminho -> diff


# --------------------------------------------------------------------------- run, etapa e ação


@dataclass(frozen=True, slots=True)
class ShaPair:
    head: str
    base: str


@dataclass(frozen=True, slots=True)
class Limits:
    max_rounds: int = DEFAULT_MAX_ROUNDS
    max_agent_minutes: int = DEFAULT_MAX_AGENT_MINUTES


@dataclass(frozen=True, slots=True)
class Gates:
    review_gate: GateMode = GateMode.MANUAL
    uat_gate: GateMode = GateMode.MANUAL


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    """O que a pessoa aprovou. As cópias congeladas ficam na pasta do run.

    Os valores iniciais somem na etapa 6 da spec 004, quando o form passa a confirmar estes campos.
    """

    revision: int
    files_sha256: Mapping[str, str]  # spec.md, plan.md, tasks.md, team-build.md, scenarios.json
    access_version: int
    gates: Gates
    limits: Limits
    goal: str = ""
    base_branch: str = ""
    commands: ProjectCommands | None = None  # None: o plano ainda não os traz
    risks: tuple[AssumedRisk, ...] = ()
    constitution_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class Run:
    run_id: str
    project_id: str  # p-…, de Project
    repo_path: Path  # a pasta da conversa: a cópia principal ou um worktree da pessoa
    feature: str  # NNN-nome
    goal: str
    base_branch: str
    state: RunState
    resume_state: RunState | None  # para onde volta após PAUSED ou WAITING_PERSON
    state_reason: str | None
    plan: PlanSnapshot | None  # None só em DRAFT
    branch: str  # factory/<run_id>
    pr: int | None
    shas: ShaPair | None
    round_no: int  # 0 antes do primeiro trabalho
    rounds_used: int  # SHAs de head distintos com ao menos um veredito válido de review ou teste
    extra_rounds: int
    extra_agent_minutes: int
    agent_ms: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Step:
    step_id: str  # <run_id>/<step>/<round>/<attempt>/<item>
    run_id: str
    name: StepName
    role: AgentRole | None  # None quando a etapa é só código
    round_no: int
    sha: str  # em BUILD, o SHA de onde o developer-factory parte
    attempt: int  # começa em 1
    item: str  # "main"; no security-factory, o nome de cada tarefa
    status: StepStatus
    session_id: str | None
    terminal_id: str | None
    harness: str | None
    model_requested: str | None
    effort: str | None
    person_intervened: bool
    started_at: datetime | None
    ended_at: datetime | None


@dataclass(frozen=True, slots=True)
class ActionKey:
    run_id: str
    step: StepName
    round_no: int
    sha: str
    kind: ActionKind
    item: str = ""  # separa tentativas, mensagens e vereditos da mesma etapa


@dataclass(frozen=True, slots=True)
class ActionRecord:
    key: ActionKey
    status: ActionStatus
    request_sha256: str
    external_id: str | None
    error: str | None
    intended_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class Lease:
    run_id: str
    epoch: int
    pid: int


# --------------------------------------------------------------------------- evidência e veredito


@dataclass(frozen=True, slots=True)
class Scenario:
    id: str
    criterion: str  # AC-NN
    kind: ScenarioKind
    title: str
    steps: str
    expected: str
    expect_exit: int = 0
    depends_on: tuple[str, ...] = ()
    main: bool = False  # um por feature: roda de novo após a entrega
    command: tuple[str, ...] = ()  # obrigatório quando main; sem shell
    needs: tuple[LimitKind, ...] = ()


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    path: str  # relativo à pasta de evidência do run
    sha256: str
    sha: str
    command: tuple[str, ...]
    started_at: datetime
    ended_at: datetime
    exit_code: int | None
    timed_out: bool
    spawn_error: str | None = None  # o programa não abriu


@dataclass(frozen=True, slots=True)
class CriterionEvidence:
    criterion: str
    scenario_id: str | None  # None na evidência do developer-factory
    producer: AgentRole | None  # None: o código
    status: ScenarioStatus
    expected: str
    observed: str
    reason: str | None  # obrigatório em BLOCKED e NOT_RUN
    records: tuple[EvidenceRecord, ...]  # ao menos 1 em PASSED e FAILED
    limit: Limit | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    criterion: str | None  # None: sem critério
    location: str  # caminho no repositório, ou id do cenário
    line: int | None
    title: str
    body: str
    fingerprint: str  # sha256 de "<criterion ou none>\n<location>"


@dataclass(frozen=True, slots=True)
class SessionReading:
    session_id: str
    role: AgentRole
    through_line: int
    classification: SessionClass
    reason_lines: tuple[int, ...]
    accepted_by: str | None  # decision_id em que a pessoa aceitou o alerta


@dataclass(frozen=True, slots=True)
class Verdict:
    schema: str
    kind: StepName  # REVIEW, TEST ou SECURITY
    run_id: str
    round_no: int
    pr: int | None  # None: run sem PR; sai com o fluxo do GitHub, no commit 3.5
    shas: ShaPair  # base preenchida por código
    decision: Decision  # calculada por código
    summary: str
    findings: tuple[Finding, ...]
    criteria: tuple[CriterionEvidence, ...]
    sessions: tuple[SessionReading, ...]  # vazio fora do security-factory
    not_verified: tuple[str, ...]
    commands: tuple[CriterionEvidence, ...] = ()
    risks: tuple[RiskResult, ...] = ()


@dataclass(frozen=True, slots=True)
class VerdictRecord:
    """Fonte do veredito. Uma linha INVALID também é gravada, e nunca vira aprovação."""

    step_id: str
    status: VerdictStatus
    reason: str | None  # obrigatório em INVALID
    verdict: Verdict | None  # obrigatório em VALID
    verdict_sha256: str | None
    raw_path: str
    created_at: datetime


# --------------------------------------------------------------------------- medição


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input: int | None
    cache_creation: int | None
    cache_read: int | None
    output: int | None


@dataclass(frozen=True, slots=True)
class TimeSegment:
    run_id: str
    kind: TimeKind
    started_at: datetime
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class StepMeasurement:
    schema: str
    step_id: str
    role: AgentRole
    specialist: str | None
    round_no: int
    harness: str
    model_requested: str
    model_used: str | None
    effort: str
    agent_ms: int | None
    turns: int | None
    tokens: TokenUsage
    cost_microusd: int | None  # custo equivalente informado pelo harness


# --------------------------------------------------------------------------- advisor-factory, acesso e pessoa


@dataclass(frozen=True, slots=True)
class Advice:
    advice_id: str
    run_id: str
    step_id: str
    trigger: str
    action: str  # texto do advisor-factory, sem confiar; o código compara com AdvisorAction
    guidance: str
    evidence: tuple[str, ...]
    outcome: AdviceOutcome
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AccessRequest:
    request_id: str
    run_id: str
    step_id: str
    kind: AccessKind
    target: str
    reason: str
    blocking: bool
    status: AccessStatus
    decision_id: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PendingDecision:
    decision_id: str
    run_id: str
    kind: DecisionKind
    subject_sha256: str  # prende a resposta ao que foi mostrado
    title: str
    context: str
    options: tuple[str, ...]
    status: DecisionStatus
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PersonAnswer:
    """Só o servidor da pessoa cria este objeto, e só a partir de um form aceito e válido."""

    decision_id: str
    subject_sha256: str
    option: str
    fields: Mapping[str, str]
    client_name: str
    answered_at: datetime


@dataclass(frozen=True, slots=True)
class InboxItem:
    item_id: int
    run_id: str
    origin: InboxOrigin
    step_id: str | None
    kind: InboxKind
    payload: Mapping[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Event:
    event_id: str  # determinístico; repetir o envio não duplica
    run_id: str
    step_id: str | None
    name: str
    data: Mapping[str, object]  # já sem segredos
    at: datetime


# --------------------------------------------------------------------------- arquivos do projeto


@dataclass(frozen=True, slots=True)
class AgentChoice:
    harness: str
    model: str
    effort: str


@dataclass(frozen=True, slots=True)
class TeamTask:
    id: str
    agents: tuple[str, ...]
    choice: AgentChoice
    why: str
    minutes: tuple[int, int, int]  # otimista, provável, pessimista


@dataclass(frozen=True, slots=True)
class ExtraAccess:
    kind: AccessKind
    target: str
    reason: str


@dataclass(frozen=True, slots=True)
class TeamBuild:
    schema: int
    feature: str
    access_version: int
    extra_access: tuple[ExtraAccess, ...]
    stages: Mapping[AgentRole, AgentChoice]  # os seis papéis são obrigatórios
    tasks: tuple[TeamTask, ...]
    limits: Limits


@dataclass(frozen=True, slots=True)
class DeliveryConfig:
    install: str  # aceita {ref}
    smoke: str
    uninstall: str


@dataclass(frozen=True, slots=True)
class FactoryConfig:
    schema: int
    language: str
    base_branch: str
    install: str
    start: str  # "" significa que não há
    health: str
    test: str
    stop: str
    checks: tuple[str, ...]
    lockfile: str
    coverage_artifact: str
    protected_paths: tuple[str, ...]
    delivery: DeliveryConfig


# --------------------------------------------------------------------------- harness


@dataclass(frozen=True, slots=True)
class HarnessInfo:
    name: str
    version: str | None
    available: bool
    logged_in: bool | None
    models: tuple[str, ...]
    efforts: tuple[str, ...]
    missing: tuple[str, ...]  # recursos obrigatórios ausentes
    limits: tuple[LimitKind, ...] = ()  # o que a proteção deste harness não deixa provar


@dataclass(frozen=True, slots=True)
class AgentTask:
    """O que abrir. Não cita harness concreto."""

    step_id: str
    role: AgentRole
    mode: LaunchMode
    choice: AgentChoice
    prompt: str
    skills: tuple[str, ...]
    output_schema: Mapping[str, object] | None  # obrigatório em HEADLESS
    work_dir: Path
    read_dirs: tuple[Path, ...]
    tools: tuple[str, ...]  # nomes neutros: read, search, edit, shell, web, factory
    extra_access: tuple[ExtraAccess, ...]
    session_id: str  # UUID criado pela factory antes de abrir
    resume: bool
    toolchain: Toolchain | None = None


@dataclass(frozen=True, slots=True)
class LaunchSpec:
    argv: tuple[str, ...]
    env: Mapping[str, str]  # ambiente completo, montado do zero
    cwd: Path
    session_id: str
    config_dir: Path
    config_sha256: str
    output_path: Path | None  # fluxo do modo HEADLESS


@dataclass(frozen=True, slots=True)
class IsolationReport:
    passed: bool
    checks: Mapping[str, bool]
    measurement: StepMeasurement | None


@dataclass(frozen=True, slots=True)
class ShellRun:
    """Um comando lido da conversa gravada pelo harness, já sem segredos."""

    command: str
    output: str
    failed: bool


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    step_id: str
    item: str
    session_id: str
    end: TurnEnd
    output: Mapping[str, object] | None  # só HEADLESS
    last_message: str | None
    transcript_path: Path | None
    transcript_lines: int | None
    denials: tuple[str, ...]  # permissões negadas e avisos da proteção
    user_message_sha256: tuple[str, ...]  # para achar mensagens que a factory não enviou
    measurement: StepMeasurement
    specialists: tuple[StepMeasurement, ...]
    shell_runs: tuple[ShellRun, ...] = ()


class Harness(Protocol):
    @property
    def name(self) -> str: ...

    def probe(self) -> HarnessInfo:
        """Até 15 s. Nunca levanta por ausência: devolve available=False."""
        ...

    def prepare(self, task: AgentTask, config_dir: Path) -> LaunchSpec:
        """Grava a configuração isolada. Repetir com a mesma entrada dá o mesmo hash.

        Entrada inválida: PermanentError, e nada é aberto.
        """
        ...

    def verify_isolation(self, task: AgentTask, spec: LaunchSpec) -> IsolationReport:
        """Teste de fuga, até 45 s. Falha, erro ou tempo esgotado: passed=False."""
        ...

    def read_outcome(self, task: AgentTask, spec: LaunchSpec) -> AgentOutcome:
        """Só leitura e repetível. Saída ausente ou ilegível: output=None, nunca um valor suposto."""
        ...

    def ask_ended(self, session_id: str, question: str, timeout_s: int) -> str:
        """Pergunta a uma cópia da sessão, só com leitura. A sessão original não muda.

        Sessão ausente: PermanentError. Tempo esgotado: TransientError.
        """
        ...


# --------------------------------------------------------------------------- Orca


@dataclass(frozen=True, slots=True)
class TerminalRef:
    terminal_id: str
    title: str
    state: TerminalState


class Orca(Protocol):
    """Tempo máximo por chamada: 15 s; criar worktree: 60 s."""

    def available(self) -> bool:
        """False quando fechado ou sem resposta. Nunca levanta."""
        ...

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        """Idempotente por name. Se existir em outro SHA, PermanentError: não reescreve trabalho."""
        ...

    def find_terminals(self, title_prefix: str) -> Sequence[TerminalRef]:
        """Falha: TransientError. Lista vazia só quando o Orca respondeu."""
        ...

    def open_terminal(self, title: str, spec: LaunchSpec) -> TerminalRef:
        """Tempo esgotado: UnknownOutcomeError. Procure pelo título antes de repetir."""
        ...

    def send(self, terminal_id: str, text: str) -> None:
        """Volta só após a confirmação de que o turno começou. Sem ela, UnknownOutcomeError."""
        ...

    def close(self, terminal_id: str) -> None:
        """Encerra o terminal e os processos dele. Terminal ausente conta como sucesso."""
        ...

    def show_page(self, title: str, path: Path) -> None:
        """Abre um arquivo local. Falha: TransientError; o run não depende disto."""
        ...


# --------------------------------------------------------------------------- GitHub e git


@dataclass(frozen=True, slots=True)
class PullRequest:
    number: int
    url: str
    open: bool
    merged: bool
    merge_sha: str | None
    shas: ShaPair  # base é a ponta atual da branch base


@dataclass(frozen=True, slots=True)
class ExternalCheck:
    """Check ou commit status que não é do GitHub Actions. Nome e link são dados de terceiros."""

    name: str  # como veio: quem mostra limpa e corta
    url: str | None  # só https, já conferido; None: sem link confiável


@dataclass(frozen=True, slots=True)
class CiResult:
    sha: str
    state: CiState
    failed_checks: tuple[str, ...]  # só do GitHub Actions: o developer-factory corrige
    log_paths: tuple[Path, ...]
    external_failures: tuple[ExternalCheck, ...]  # FAILED só com estes: REQUIRED_CHECK passou, e a pessoa resolve


@dataclass(frozen=True, slots=True)
class CoverageReport:
    sha: str
    available: bool
    uncovered_new_lines: Mapping[str, tuple[int, ...]]


class GitHub(Protocol):
    """Único lugar com credencial do GitHub. Aqui `project_id` é OWNER/REPO. Tempo máximo por chamada: 60 s.

    Leitura que falha: TransientError. Escrita com tempo esgotado: UnknownOutcomeError.
    Falta de permissão: PermanentError.
    """

    def auth_problems(self) -> Sequence[str]: ...

    def branch_head(self, project_id: str, branch: str) -> str | None: ...

    def push(self, project_id: str, source: Path, sha: str, branch: str) -> None:
        """Sai do espelho da factory, sem hooks e sem forçar. Se a ponta já é sha, não faz nada."""
        ...

    def find_pr(self, project_id: str, branch: str) -> PullRequest | None:
        """Procura em abertos, fechados e mesclados."""
        ...

    def get_pr(self, project_id: str, pr: int) -> PullRequest: ...

    def open_pr(self, project_id: str, branch: str, base: str, title: str, body: str) -> PullRequest: ...

    def set_pr_body(self, project_id: str, pr: int, body: str) -> None: ...

    def find_comment(self, project_id: str, pr: int, marker: str) -> str | None:
        """Só conta comentário que começa com marker e é do login em uso."""
        ...

    def add_comment(self, project_id: str, pr: int, body: str) -> str: ...

    def ci(self, project_id: str, sha: str, out_dir: Path) -> CiResult:
        """PASSED exige REQUIRED_CHECK, do GitHub Actions, com success neste SHA, e nenhum outro pendente ou com falha.

        MISSING: nada pendente, e REQUIRED_CHECK não apareceu ou foi pulado, mesmo que outros checks tenham concluído.
        """
        ...

    def coverage(self, project_id: str, shas: ShaPair, out_dir: Path) -> CoverageReport:
        """Lê o artefato do CI como dado. Ausente ou ilegível: available=False."""
        ...

    def snapshot_pr(self, project_id: str, pr: int, sha: str, out_dir: Path) -> Sequence[str]:
        """Grava diff e arquivos como dado e devolve os caminhos alterados. SHA mudou: StaleShaError."""
        ...

    def merge(self, project_id: str, pr: int, shas: ShaPair) -> MergeOutcome:
        """Confere a base e envia o SHA esperado do head. Nunca usa poder de administrador."""
        ...

    def configure_repository(self, project_id: str, base_branch: str, required_check: str) -> Sequence[str]:
        """Idempotente. Devolve o que não pôde configurar."""
        ...


class Workspace(Protocol):
    """Git local, sem rede e sem credencial. Tempo máximo por comando do git: 30 s.

    No repositório da pessoa, escreve só objetos e branches `factory/*`. A pasta de trabalho, o índice, HEAD, a config,
    o reflog, o stash e as branches dela são só leitura. Exceção: o primeiro commit, em `start_repository`.
    """

    def locate_project(self, path: Path) -> tuple[Path, str]:
        """Raiz da cópia principal e primeiro commit ("" se não há), para `save_project`.

        Subpasta, submódulo, repositório bare ou `.git` separado: PermanentError, com a explicação.
        """
        ...

    def head(self, worktree: Path) -> str: ...

    def branch_head(self, repo: Path, branch: str) -> str | None:
        """Ponta da branch local com este nome exato. None: não existe."""
        ...

    def current_branch(self, repo: Path) -> str | None:
        """None: HEAD solto. A branch pode ainda não ter commit."""
        ...

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool: ...

    def uncommitted(self, worktree: Path) -> Sequence[str]:
        """Arquivos rastreados com mudança sem commit. O que não é rastreado fica de fora: não vai no push."""
        ...

    def file_at(self, worktree: Path, sha: str, name: str) -> bytes | None:
        """O arquivo como está no commit. None se não existe ou não é um arquivo comum."""
        ...

    def changed_paths(self, worktree: Path, shas: ShaPair) -> Sequence[str]: ...

    def snapshot(self, repo: Path, shas: ShaPair, out_dir: Path) -> Sequence[str]:
        """Grava `pr.diff` e `files/` a partir dos commits, e devolve os caminhos alterados.

        Nome hostil ou mudança grande demais: PermanentError, e `out_dir` fica como estava.
        """
        ...

    def commit_files(self, repo: Path, parent: str, files: Mapping[str, bytes], branch: str, message: str) -> str:
        """Cria a branch `factory/…` com um commit: `parent` mais estes arquivos. Devolve o SHA.

        Nunca move branch que existe: PermanentError. Repetir o mesmo pedido devolve o mesmo SHA.
        """
        ...

    def start_repository(self, path: Path, message: str) -> str:
        """Inicia o Git na pasta e grava um primeiro commit vazio, sem nenhum arquivo da pessoa.

        Idempotente: se já há commit, só devolve o SHA atual. Pasta dentro de outro repositório: PermanentError.
        """
        ...

    def discard_worktree(self, repo: Path, worktree: Path, branch: str) -> None:
        """Apaga o worktree de um verificador e a branch dele, `factory/<run>-<etapa>`, mesmo com sobras. Idempotente.

        Outra branch, ou pasta que não é o worktree dela: PermanentError, e nada é apagado.
        """
        ...

    def commit_frozen_spec(self, worktree: Path, files: Mapping[str, Path]) -> str: ...

    def merge_base_into(self, worktree: Path, base_sha: str) -> str | None:
        """Devolve o novo head. Conflito: desfaz a tentativa e devolve None."""
        ...


# --------------------------------------------------------------------------- histórico e relógio


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    run_id: str
    step_id: str | None
    at: datetime
    text: str


@dataclass(frozen=True, slots=True)
class HistoryResult:
    available: bool  # False: fora do ar. Diferente de lista vazia
    entries: tuple[HistoryEntry, ...]
    truncated: bool


class History(Protocol):
    """Langfuse. Nunca levanta e nunca atrasa o run: até 5 s por chamada."""

    def export(self, events: Sequence[Event], steps: Sequence[StepMeasurement]) -> bool:
        """False: tente depois. O registro guarda a fila."""
        ...

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        """Não devolve conversa de agente, só eventos, erros e saídas de comando."""
        ...


class Clock(Protocol):
    """Não falha. O teste usa um relógio falso."""

    def now(self) -> datetime: ...

    def monotonic_ms(self) -> int: ...

    def sleep(self, seconds: float) -> None: ...


# --------------------------------------------------------------------------- registro, por papel


class RunReader(Protocol):
    """Leitura. Banco ocupado por mais de 5 s: TransientError."""

    def get_run(self, run_id: str) -> Run | None: ...

    def active_run(self) -> Run | None: ...

    def steps(self, run_id: str, round_no: int | None = None) -> Sequence[Step]: ...

    def verdict(self, run_id: str, kind: StepName, shas: ShaPair) -> VerdictRecord | None:
        """Confere hash, run, PR e SHAs. Qualquer divergência: None."""
        ...

    def open_decisions(self, run_id: str) -> Sequence[PendingDecision]: ...

    def access_requests(self, run_id: str) -> Sequence[AccessRequest]: ...

    def measurements(self, run_id: str) -> Sequence[StepMeasurement]: ...

    def time_segments(self, run_id: str) -> Sequence[TimeSegment]: ...


class PersonRegistry(RunReader, Protocol):
    """Só o servidor MCP da pessoa recebe esta interface."""

    def find_project(self, path: Path, root_commit: str) -> Project | None:
        """O projeto desta cópia principal, sem gravar. `path` diferente do pedido: a pasta foi movida."""
        ...

    def save_project(self, path: Path, root_commit: str) -> Project:
        """Acha ou cria, e guarda onde a pasta está agora. Movida com run ativo: InvalidContractError."""
        ...

    def approve_constitution(self, project_id: str, sha256: str, client_name: str) -> Project: ...

    def last_commands(self, project_id: str) -> ProjectCommands | None:
        """Os do último plano aprovado: proposta para o próximo, e nunca aprovação."""
        ...

    def create_draft(self, project_id: str, repo_path: Path, feature: str, goal: str, base_branch: str) -> Run: ...

    def open_plan_decision(self, run_id: str, plan: PlanSnapshot) -> PendingDecision: ...

    def open_cancel_decision(self, run_id: str) -> PendingDecision: ...

    def answer(self, answer: PersonAnswer) -> None:
        """Atômico. Assunto mudou: StaleShaError, e nada é gravado. Repetir a mesma resposta é inócuo."""
        ...

    def post(self, run_id: str, kind: InboxKind, payload: Mapping[str, object]) -> int: ...


class AgentRegistry(Protocol):
    """Preso a uma etapa ao ser criado. Não tem operação de aprovar, e não aceita run ou papel."""

    @property
    def step_id(self) -> str: ...

    def request_access(self, kind: AccessKind, target: str, reason: str, blocking: bool) -> AccessRequest: ...

    def access_status(self, request_id: str) -> AccessRequest | None:
        """None também quando o pedido é de outra etapa."""
        ...

    def finish(self, outcome: AgentFinish, summary: str, evidence: Sequence[CriterionEvidence]) -> None:
        """Só a primeira chamada por turno vale."""
        ...


class ExecutorRegistry(RunReader, Protocol):
    """Só o executor recebe. Toda escrita confere a época da trava: se mudou, LeaseLostError."""

    def acquire(self, run_id: str) -> Lease: ...

    def release(self, lease: Lease) -> None: ...

    def transition(self, lease: Lease, expected: RunState, event: RunEvent, to: RunState, reason: str | None) -> Run:
        """Atômica com o evento. Estado diferente de expected: InvalidContractError."""
        ...

    def set_shas(self, lease: Lease, shas: ShaPair, pr: int | None = None) -> Run: ...

    def start_round(self, lease: Lease) -> int: ...

    def raise_limits(self, lease: Lease, rounds: int, agent_minutes: int) -> None: ...

    def begin_action(self, lease: Lease, key: ActionKey, request_sha256: str) -> ActionRecord:
        """Devolve a ação existente se a chave já existir. Mesma chave com outro pedido: InvalidContractError."""
        ...

    def finish_action(
        self, lease: Lease, key: ActionKey, status: ActionStatus, external_id: str | None, error: str | None
    ) -> None: ...

    def unfinished_actions(self, run_id: str) -> Sequence[ActionRecord]: ...

    def save_step(self, lease: Lease, step: Step) -> None: ...

    def save_outcome(self, lease: Lease, outcome: AgentOutcome) -> None: ...

    def outcomes(self, run_id: str, name: StepName, round_no: int, attempt: int) -> Sequence[AgentOutcome]: ...

    def save_verdict(self, lease: Lease, record: VerdictRecord) -> None: ...

    def fingerprints(self, run_id: str, before_round: int) -> Sequence[str]: ...

    def save_advice(self, lease: Lease, advice: Advice) -> None: ...

    def decide_access(self, lease: Lease, request_id: str, status: AccessStatus, decision_id: str | None) -> None: ...

    def open_decision(self, lease: Lease, decision: PendingDecision) -> None: ...

    def auto_gate(self, lease: Lease, kind: DecisionKind, shas: ShaPair) -> None:
        """Só REVIEW_GATE e UAT_GATE, e só se a pessoa escolheu auto. Senão, InvalidContractError.

        UAT_GATE com algum veredito RESERVATIONS também é recusado: o aceite é da pessoa.
        """
        ...

    def take_answers(self, lease: Lease) -> Sequence[PersonAnswer]: ...

    def take_inbox(self, lease: Lease) -> Sequence[InboxItem]: ...

    def add_segment(self, lease: Lease, segment: TimeSegment) -> None: ...

    def add_event(self, lease: Lease, event: Event) -> None: ...

    def unexported_events(self, limit: int) -> Sequence[Event]: ...

    def mark_exported(self, event_ids: Sequence[str]) -> None: ...


# --------------------------------------------------------------------------- portas internas


@dataclass(frozen=True, slots=True)
class VerificationContext:
    run: Run
    shas: ShaPair
    attempt: int
    choice: AgentChoice
    frozen_dir: Path  # spec, plano e cenários aprovados
    input_dir: Path  # nova pasta, montada só por código
    work_dir: Path
    evidence_dir: Path
    scenarios: tuple[Scenario, ...]
    scenarios_sha256: str
    changed_paths: tuple[str, ...]
    coverage: CoverageReport
    ended_sessions: tuple[AgentOutcome, ...]
    other_verifiers_ended: bool
    accepted_alerts: tuple[SessionReading, ...]
    lockfile: str = ""  # caminho que o LockfileGuard já conferiu antes do push; vazio se não há
    commands: tuple[Scenario, ...] = ()
    risks: tuple[AssumedRisk, ...] = ()
    limits: tuple[LimitKind, ...] = ()
    accepted_limits: tuple[str, ...] = ()
    reservations: tuple[str, ...] = ()
    toolchain: Toolchain | None = None


@dataclass(frozen=True, slots=True)
class NextTasks:
    """tasks vazio e waiting=False: pode chamar collect."""

    tasks: tuple[AgentTask, ...]
    waiting: bool = False


class Verifier(Protocol):
    """reviewer-factory, tester-factory e security-factory.

    O orquestrador abre os agentes; o verificador só descreve e valida.
    """

    @property
    def kind(self) -> StepName: ...

    def next_tasks(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> NextTasks:
        """Repetível: mesma entrada, mesmas tarefas. Não guarda estado na memória."""
        ...

    def collect(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> VerdictRecord:
        """Saída ruim vira INVALID com motivo. Não levanta por culpa do agente."""
        ...


@dataclass(frozen=True, slots=True)
class DependencyReport:
    status: DependencyStatus
    problems: Mapping[str, tuple[str, ...]]  # pacote e versão -> motivos
    subject_sha256: str  # hash do lockfile


@dataclass(frozen=True, slots=True)
class Delivery:
    """O relatório da entrega: o que foi provado, e o que não foi."""

    branch: str
    shas: ShaPair
    worktree: Path
    commands: tuple[CriterionEvidence, ...]
    criteria: tuple[CriterionEvidence, ...]
    risks: tuple[RiskResult, ...]
    dependencies: DependencyReport | None
    not_verified: tuple[str, ...]


class DependencyGuard(Protocol):
    def check(self, lockfile: Path, base_lockfile: Path | None) -> DependencyReport:
        """Até 120 s. Sem rede ou resposta incompleta: UNVERIFIABLE, nunca APPROVED."""
        ...


class SecretScanner(Protocol):
    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        """Confere todos os commits do intervalo. Ferramenta falhou: PermanentError; o push não sai."""
        ...


class Redactor(Protocol):
    def redact(self, text: str) -> str:
        """Idempotente. Esconde padrões e também valores secretos já vistos."""
        ...

    def learn(self, text: str) -> None: ...


class ExecutorLauncher(Protocol):
    def ensure_running(self, run_id: str) -> bool:
        """Abre um executor separado se não houver um vivo. True quando há um vivo em até 10 s."""
        ...


# --------------------------------------------------------------------------- preparação do projeto


@dataclass(frozen=True, slots=True)
class CheckItem:
    name: str
    ok: bool
    detail: str  # nunca contém segredo
    fix: str | None  # o que a pessoa faz para resolver


@dataclass(frozen=True, slots=True)
class PlannedFile:
    path: str  # relativo à raiz do projeto
    content: str
    replaces: bool  # True: existe e a pessoa precisa saber


@dataclass(frozen=True, slots=True)
class PreparationPlan:
    github_name: str | None  # OWNER/REPO, se houver remoto no GitHub; só o fluxo antigo o usa, e sai no commit 3.5
    project_path: Path
    base_branch: str
    base_sha: str
    branch: str  # a branch local que `apply` cria
    files: tuple[PlannedFile, ...]
    kept: tuple[str, ...]  # existentes e preservados


@dataclass(frozen=True, slots=True)
class PreparationResult:
    branch: str | None  # None: nada a mudar
    pending: tuple[str, ...]


class ProjectSetup(Protocol):
    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]: ...

    def plan(self, project_path: Path) -> PreparationPlan:
        """Só leitura. Projeto sem commit ou sem linguagem suportada: PermanentError."""
        ...

    def apply(self, plan: PreparationPlan) -> PreparationResult:
        """Idempotente. Cria uma branch local e nunca escreve na branch base."""
        ...


@dataclass(frozen=True, slots=True)
class CommandResult:
    exit_code: int | None  # None: tempo esgotado
    output_path: Path


class CommandRunner(Protocol):
    """Executa os comandos de entrega do factory.yml da base, depois do merge. Sem shell."""

    def run(self, argv: Sequence[str], cwd: Path, log: Path, timeout_s: int) -> CommandResult: ...
