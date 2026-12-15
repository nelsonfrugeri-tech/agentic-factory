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
# O único endereço da factory para a pessoa: instala, atualiza, conserta e tira.
INSTALL_COMMAND: Final = "curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh"
CLAUDE_MIN_VERSION: Final = (2, 1, 319)  # denyInsteadOfPrompting; --restricted e onFailure são anteriores

DEFAULT_MAX_ROUNDS: Final = 5
DEFAULT_MAX_AGENT_MINUTES: Final = 510  # 8,5 h
POLL_SECONDS: Final = 30
MAX_ATTEMPTS_PER_STEP: Final = 2
TERMINAL_PREFIX: Final = "factory"
# Mudar um destes para o run e pergunta à pessoa: são as regras de quem avalia o trabalho.
PROTECTED_PATHS: Final = (".github/**", ".specify/**", ".claude/**", ".mcp.json", "AGENTS.md", "CLAUDE.md")
# Spec-kit no projeto (B-01, B-14): o preset em commit marca a adoção; a constitution em commit é a que vale.
FACTORY_PRESET: Final = ".specify/presets/factory-cycle/preset.yml"
CONSTITUTION_PATH: Final = ".specify/memory/constitution.md"
ADOPTION_PREFIX: Final = "factory/adopt-"  # + os 12 primeiros caracteres do SHA da base


# --------------------------------------------------------------------------- enums


class RunState(StrEnum):
    DRAFT = "draft"
    BUILDING = "building"
    CHECKING = "checking"
    VERIFYING = "verifying"
    REVIEW_GATE = "review_gate"
    UAT_GATE = "uat_gate"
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
    CHECKED = "checked"
    ALL_APPROVED = "all_approved"
    VERIFIED_WITH_RESERVATIONS = "verified_with_reservations"
    REJECTED = "rejected"
    HEAD_CHANGED = "head_changed"
    BASE_CHANGED = "base_changed"
    GATE_ACCEPTED = "gate_accepted"
    GATE_REFUSED = "gate_refused"
    PERSON_NEEDED = "person_needed"
    PERSON_ANSWERED = "person_answered"
    DEPENDENCY_DOWN = "dependency_down"
    DEPENDENCY_BACK = "dependency_back"
    PAUSE_REQUESTED = "pause_requested"
    RESUME_REQUESTED = "resume_requested"
    CANCEL_CONFIRMED = "cancel_confirmed"


class StepName(StrEnum):
    BUILD = "build"
    CHECK = "check"
    REVIEW = "review"
    TEST = "test"
    SECURITY = "security"
    ADVISE = "advise"


VERIFICATION_STEPS: Final = (StepName.REVIEW, StepName.TEST, StepName.SECURITY)


class AgentRole(StrEnum):
    """O valor é o nome da persona: o arquivo do agente é team-factory/agents/<valor>.md."""

    DEVELOPER = "developer-factory"
    REVIEWER = "reviewer-factory"
    TESTER = "tester-factory"
    SECURITY = "security-factory"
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
    """APPROVE e RESERVATIONS chegam à entrega; com RESERVATIONS, só com o aceite da pessoa.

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


class NextStep(StrEnum):
    """O próximo passo do projeto, que só o código decide (B-01). A skill lê este código e escolhe o modo."""

    START_GIT = "start_git"
    PICK_BRANCH = "pick_branch"
    ADOPT_SPEC_KIT = "adopt_spec_kit"
    STUDY = "study"
    WRITE_CONSTITUTION = "write_constitution"
    COMMIT_CONSTITUTION = "commit_constitution"
    SIGN_CONSTITUTION = "sign_constitution"
    NEW_FEATURE = "new_feature"
    PLAN = "plan"
    REVIEW_SPEC = "review_spec"  # a crítica do advisor-factory falta, ou é de outra versão dos arquivos (B-13)
    BUILDING = "building"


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
    HEADLESS = "headless"  # reviewer-factory, security-factory, advisor-factory: saída por JSON Schema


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
    SPEC_REVIEW = "spec_review"  # a pessoa pede a crítica da spec congelada (B-13)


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
    """A branch do run ou a base mudou. O resultado em mãos não vale mais."""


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
    uncommitted: bool  # a constitution da pasta é diferente da que está em commit na base
    next_step: NextStep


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
    main: bool = False  # um por feature: o que a pessoa repete no UAT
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
    stages: Mapping[AgentRole, AgentChoice]  # os cinco papéis são obrigatórios
    tasks: tuple[TeamTask, ...]
    limits: Limits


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
    advice: str | None = None  # o que a pessoa faz para a conferência passar, escrito pelo adaptador do harness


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


# --------------------------------------------------------------------------- git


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
        """Arquivos rastreados com mudança sem commit. O que não é rastreado fica de fora: não entra na branch."""
        ...

    def file_at(self, worktree: Path, sha: str, name: str) -> bytes | None:
        """O arquivo como está no commit. None se não existe ou não é um arquivo comum."""
        ...

    def files_at(self, repo: Path, sha: str) -> Sequence[str]:
        """Todos os caminhos rastreados no commit, de qualquer tipo, em ordem."""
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
        """Confere hash, run e SHAs. Qualquer divergência: None."""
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

    def set_goal(self, run_id: str, goal: str) -> Run:
        """Troca o objetivo de um rascunho sem plano aprovado. Fora disso, vazio ou multilinha: InvalidContractError."""
        ...

    def draft_of(self, project_id: str) -> Run | None:
        """O rascunho mais novo do projeto. None: não há."""
        ...

    def last_ended(self, project_id: str) -> Run | None:
        """O run mais novo do projeto que já terminou: entregue, não entregue ou cancelado. None: não há."""
        ...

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

    def set_shas(self, lease: Lease, shas: ShaPair) -> Run: ...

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
    ended_sessions: tuple[AgentOutcome, ...]
    other_verifiers_ended: bool
    accepted_alerts: tuple[SessionReading, ...]
    lockfile: str = ""  # caminho que o LockfileGuard já conferiu em `checking`; vazio se não há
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


class Packages(Protocol):
    """Dependências em qualquer linguagem (contracts.md da spec 004, seção A). O executor não conhece linguagem.

    `program` é o `argv[0]` do comando de instalar confirmado. `files` e `base`: os arquivos da raiz do commit.
    """

    def limits(self, commands: ProjectCommands, files: Sequence[str]) -> tuple[Limit, ...]:
        """O que a factory não sabe preparar neste projeto. `files`: todos os caminhos do commit."""
        ...

    def check(self, program: str, files: Mapping[str, bytes], base: Mapping[str, bytes]) -> DependencyReport:
        """Sem regra para o gerenciador: NOT_COVERED. Sem rede: UNVERIFIABLE, nunca APPROVED."""
        ...

    def fetch(self, program: str, files: Mapping[str, bytes], store: Path) -> FetchResult:
        """Baixa fora do sandbox só o que o manifesto pede, para os agentes só lerem. Até 300 s."""
        ...

    def toolchain(self, programs: Sequence[str], deps: Path | None, cache: Path, online: bool) -> Toolchain: ...

    def lockfile(self, program: str) -> str | None:
        """O arquivo da raiz que `check` confere por inteiro. O reviewer-factory não o recebe; None: nenhum."""
        ...


class SecretScanner(Protocol):
    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        """Confere todos os commits do intervalo. Ferramenta falhou: PermanentError, e o run não segue."""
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
class ProjectMap:
    """Mapa do Graphify de um commit, fora do projeto. É índice para achar código, nunca evidência."""

    folder: Path  # FACTORY_HOME/maps/<project_id>/<base_sha[:12]>
    # None nos dois: o Graphify não achou código numa linguagem que ele lê. A leitura é direta, sem mapa.
    graph: Path | None  # graph.json, que os comandos de leitura do Graphify recebem em --graph
    report: Path | None  # GRAPH_REPORT.md
    graphify: str  # versão
    code_files: int  # arquivos rastreados que o Graphify leu como código
    program: Path  # o graphify da factory, para os comandos que só leem `graph`


class ProjectSetup(Protocol):
    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]: ...

    def plan(self, project_path: Path) -> AdoptionPlan:
        """Só leitura. A base é a branch atual. Sem commit ou com HEAD solto: PermanentError.

        `files` traz só o que não existe na base; o que existe com outro conteúdo fica em `different`, com a diferença.
        """
        ...

    def apply(self, plan: AdoptionPlan) -> str:
        """Cria a branch de adoção a partir da base, com os arquivos de `files`. Devolve o SHA. Idempotente."""
        ...

    def project_map(self, project_id: str, base_sha: str | None) -> ProjectMap | None:
        """O mapa já feito para este commit; com `base_sha` None, o mais novo de qualquer commit. Só leitura."""
        ...

    def map_project(self, repo: Path, base_sha: str, project_id: str) -> ProjectMap:
        """Gera o mapa dos arquivos rastreados em `base_sha`, sem rede e sem gravar no projeto.

        Sem o Graphify da factory: TransientError, com o conserto. Falha do Graphify: PermanentError.
        """
        ...

    def speckit_env(self) -> Mapping[str, str]:
        """O ambiente que os scripts de `.specify/` precisam, como SPECKIT_PYTHON_EXECUTABLE."""
        ...
