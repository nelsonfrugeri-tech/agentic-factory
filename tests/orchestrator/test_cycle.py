"""O caminho feliz e os desvios, com o executor de verdade e o mundo de mentira."""

import itertools
from collections.abc import Callable

import pytest

from factory.contracts import DecisionKind, InboxKind, RunState, StepName, TimeKind
from tests.orchestrator.fakes import GUARD_LINK, SECRET, World, add_commit

Make = Callable[..., World]


def state_of(world: World) -> tuple[RunState, list[DecisionKind]]:
    return world.run.state, world.decisions()


def waiting(kind: DecisionKind) -> tuple[RunState, list[DecisionKind]]:
    return RunState.WAITING_PERSON, [kind]


# --------------------------------------------------------------------------- caminho feliz


def test_do_plano_aprovado_a_entrega(make: Make) -> None:
    world = make()
    run = world.execute()
    assert run.state is RunState.DELIVERED, run.state_reason
    assert (run.round_no, run.rounds_used) == (1, 1)
    state = world.disk.read()
    (pr,) = state["prs"]
    assert pr["merged"] and state["installed"] == pr["merge_sha"]
    assert "| AC-01 | passed |" in pr["body"] and "@​todos" in pr["body"]
    for body in state["comments"]:
        assert body.count("<!--") == 1 and body.startswith("<!-- factory-verdict kind=")
        assert pr["merged_head"] in body.splitlines()[0]


def test_tempo_de_relogio_fecha_sem_sobreposicao(make: Make) -> None:
    world = make(script={"reviewer-factory": ["hang", "approve"]})
    run = world.execute()
    segments = world.person.time_segments(world.run_id)
    assert all(a.ended_at <= b.started_at for a, b in itertools.pairwise(segments))
    covered = sum((item.ended_at - item.started_at).total_seconds() for item in segments)
    total = (run.updated_at - run.created_at).total_seconds()
    assert total > 900 and abs(covered - total) <= total * 0.05
    assert TimeKind.AGENT in {item.kind for item in segments}


def test_security_recebe_copia_das_tres_conversas(make: Make) -> None:
    world = make()
    world.execute()
    (read,) = world.disk.effects("security_read")
    assert read["roles"] == ["build", "review", "test"]
    assert all(str(world.folder / "sessions") in path for path in read["paths"])
    assert {event["project"] for event in world.disk.effects("exported")} == {world.run.project_id}


# --------------------------------------------------------------------------- rodadas e limites


def test_reprovacao_volta_ao_developer_e_sha_novo_refaz_os_tres(make: Make) -> None:
    world = make(script={"reviewer-factory": ["reject"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.rounds_used == 2
    first, second = world.started("build")
    assert second["session"] == first["session"] and second["resume"]
    assert "Falta um item" in second["prompt"] and "app-1.py:3" in second["prompt"]
    for name in ("review", "test", "security"):
        assert len(world.started(name)) == 2
    heads = world.rows("SELECT DISTINCT head_sha FROM verdicts")
    assert len(heads) == 2
    assert len(world.disk.effects("pr_open")) == 1


def test_mesmo_achado_para_mesmo_com_gates_auto(make: Make) -> None:
    script = {"reviewer-factory": ["reject:app.py", "reject:app.py"], "advisor-factory": ["retry_step"]}
    world = make(script=script)
    world.execute()
    assert state_of(world) == waiting(DecisionKind.SAME_FINDING)
    assert world.rows("SELECT outcome FROM advice") == [("shown_to_person",)]
    assert "Faça assim." in world.person.open_decisions(world.run_id)[0].context
    world.decide("corrigir de novo", comment="olhe o último item")
    assert world.execute().state is RunState.DELIVERED
    assert "olhe o último item" in world.started("build")[-1]["prompt"]


def test_limite_de_rodadas_para_e_a_pessoa_escolhe_quanto(make: Make) -> None:
    world = make(max_rounds=2, script={"reviewer-factory": ["reject", "reject"]})
    run = world.execute()
    assert state_of(world) == waiting(DecisionKind.LIMIT) and run.rounds_used == 2
    opened = len(world.disk.effects("agent_start"))
    again = world.execute()  # retomada: os contadores continuam, e nada novo abre
    assert (again.rounds_used, again.agent_ms) == (run.rounds_used, run.agent_ms)
    assert len(world.disk.effects("agent_start")) == opened
    world.decide("continuar", rounds="1")
    run = world.execute()
    assert run.state is RunState.DELIVERED and (run.rounds_used, run.extra_rounds) == (3, 1)


def test_ultima_rodada_aprovada_segue(make: Make) -> None:
    world = make(max_rounds=2, script={"reviewer-factory": ["reject"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.rounds_used == 2
    assert world.rows("SELECT count(*) FROM decisions WHERE kind = 'limit'") == [(0,)]


def test_limite_de_tempo_de_agente(make: Make) -> None:
    world = make(agent_ms=200 * 60_000)
    world.execute()
    assert state_of(world) == waiting(DecisionKind.LIMIT)
    assert world.disk.read()["terminals"] == {} and world.disk.effects("merge") == []
    world.decide("encerrar")
    assert world.execute().state is RunState.NOT_DELIVERED


def test_mudar_o_plano_exige_nova_aprovacao_e_segue_no_mesmo_pr(make: Make) -> None:
    world = make(max_rounds=1, script={"reviewer-factory": ["reject"]})
    world.execute()
    world.decide("mudar o plano")
    assert world.execute().state is RunState.DRAFT
    opened = len(world.started("build"))
    assert world.execute().state is RunState.DRAFT and len(world.started("build")) == opened
    spec = world.disk.root / "repo" / "specs" / "003-listar-itens"
    (spec / "spec.md").write_text("spec nova")
    (spec / "team-build.md").write_text((spec / "team-build.md").read_text().replace("max_rounds: 1", "max_rounds: 4"))
    world.approve_plan(2, "auto")
    assert world.execute().state is RunState.DELIVERED
    last = world.started("build")[-1]
    assert not last["resume"] and "O plano mudou" in last["prompt"]
    assert len(world.disk.effects("pr_open")) == 1


# --------------------------------------------------------------------------- gates e merge


def test_gate_manual_nunca_e_pulado(make: Make) -> None:
    world = make(gates="manual")
    for _ in range(3):
        assert world.execute().state is RunState.REVIEW_GATE
    world.decide("aceitar")
    for _ in range(3):
        assert world.execute().state is RunState.UAT_GATE
    assert world.disk.effects("merge") == []
    world.decide("aceitar")
    assert world.execute().state is RunState.DELIVERED


def test_gate_recusado_leva_o_texto_ao_developer(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    world.decide("recusar", comment="faltou o total")
    assert world.execute().state is RunState.REVIEW_GATE
    assert "faltou o total" in world.started("build")[-1]["prompt"]
    assert len(world.started("review")) == 2


def test_commit_da_pessoa_no_pr_refaz_tudo(make: Make) -> None:
    world = make(gates="manual")
    old = world.execute().shas
    state = world.disk.read()
    branch = world.run.branch
    head = state["branches"][branch]
    files = state["commits"][head]["files"] | {"pessoa.py": "x"}
    state["branches"][branch] = add_commit(state, [head], files, "da pessoa")
    world.disk.write(state)
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE
    assert run.shas and old and run.shas.head == state["branches"][branch] != old.head
    assert run.round_no == 2 and all(len(world.started(name)) == 2 for name in ("review", "test", "security"))
    assert len(world.started("build")) == 1


def move_base(world: World, **change: object) -> str:
    state = world.disk.read()
    base = state["branches"]["main"]
    moved = add_commit(state, [base], state["commits"][base]["files"] | {"outro.py": "y"}, "na base")
    state["branches"]["main"] = moved
    world.disk.write(state | change)
    return moved


def test_base_nova_e_juntada_e_refaz_tudo(make: Make) -> None:
    world = make(gates="manual")
    old = world.execute().shas
    moved = move_base(world)
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas and old
    assert run.shas.base == moved and run.shas.head != old.head
    assert len(world.started("review")) == 2
    world.decide("aceitar")
    world.execute()
    world.decide("aceitar")
    assert world.execute().state is RunState.DELIVERED


def test_conflito_com_a_base_volta_ao_developer(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    moved = move_base(world)
    world.disk.change(conflicts=[moved], script={"developer-factory": ["solve"]})
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas and run.shas.base == moved
    assert f"git merge {moved}" in world.started("build")[1]["prompt"]


TAMPERED = {
    "ausente": "DELETE FROM verdicts WHERE kind = '{kind}'",
    "hash": "UPDATE verdicts SET verdict_sha256 = 'x' WHERE kind = '{kind}'",
    "outro sha": "UPDATE verdicts SET head_sha = '" + "d" * 40 + "' WHERE kind = '{kind}'",
    "invalido": "UPDATE verdicts SET status = 'invalid', verdict_json = NULL, verdict_sha256 = NULL, decision = NULL,"
    " reason = 'x' WHERE kind = '{kind}'",
    "conteudo": "UPDATE verdicts SET verdict_json = replace(verdict_json, 'resumo', 'trocado') WHERE kind = '{kind}'",
}


@pytest.mark.parametrize("kind", [StepName.REVIEW, StepName.TEST, StepName.SECURITY])
@pytest.mark.parametrize("how", sorted(TAMPERED))
def test_merge_nao_acontece_com_veredito_que_nao_confere(make: Make, kind: StepName, how: str) -> None:
    world = make(gates="manual")
    world.execute()
    world.decide("aceitar")
    assert world.execute().state is RunState.UAT_GATE
    world.rows(TAMPERED[how].format(kind=kind))
    world.decide("aceitar")
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert world.disk.effects("merge") == []
    assert str(kind) in world.person.open_decisions(world.run_id)[0].context


def test_pr_fechado_fora_da_factory_para_o_run(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    state = world.disk.read()
    state["prs"][0]["open"] = False
    world.disk.write(state)
    world.execute()
    assert DecisionKind.UNFORESEEN in world.decisions() and world.run.state is RunState.WAITING_PERSON


# --------------------------------------------------------------------------- antes do push


def test_segredo_nunca_sai_do_mac(make: Make) -> None:
    world = make(script={"developer-factory": ["secret", "rewrite"]})
    assert world.execute().state is RunState.DELIVERED
    assert "segredo" in world.started("build")[1]["prompt"]
    (push,) = world.disk.effects("push")
    assert SECRET not in str(world.disk.read()["commits"][push["sha"]])
    assert SECRET not in (world.disk.home / "factory.db").read_bytes().decode("latin-1")


@pytest.mark.parametrize(
    ("act", "kind"), [("protected", DecisionKind.PROTECTED_PATH), ("lock-bad", DecisionKind.DEPENDENCY)]
)
def test_caminho_protegido_e_dependencia_ruim_param_antes_do_push(make: Make, act: str, kind: DecisionKind) -> None:
    world = make(script={"developer-factory": [act]})
    world.execute()
    assert state_of(world) == waiting(kind)
    assert world.disk.effects("push") == []
    world.decide("permitir")
    assert world.execute().state is RunState.DELIVERED


def test_dependencia_recusada_volta_ao_developer(make: Make) -> None:
    world = make(script={"developer-factory": ["lock-bad", "lock-good"]})
    world.execute()
    world.decide("recusar")
    assert world.execute().state is RunState.DELIVERED
    assert "recusou a dependência" in world.started("build")[1]["prompt"]


def test_recusa_da_mesma_dependencia_pergunta_de_novo(make: Make) -> None:
    world = make(script={"developer-factory": ["lock-bad", "work"]})
    world.execute()
    world.decide("recusar")
    world.execute()
    assert state_of(world) == waiting(DecisionKind.DEPENDENCY)


def test_lockfile_que_vira_link_e_recusado(make: Make) -> None:
    world = make(script={"developer-factory": ["link", "lock-good"]})
    assert world.execute().state is RunState.DELIVERED
    assert "arquivo comum" in world.started("build")[1]["prompt"]


def test_mudanca_sem_commit_volta_com_o_nome_do_arquivo(make: Make) -> None:
    world = make(script={"developer-factory": ["dirty", "work"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.round_no == 1
    assert "app.py" in world.started("build")[1]["prompt"]


def test_dependencia_nao_verificavel_pausa_e_volta_sozinha(make: Make) -> None:
    world = make(script={"developer-factory": ["lock-good"]}, packages_down=2)
    assert world.execute().state is RunState.DELIVERED
    names = [event["name"] for event in world.disk.effects("exported")]
    assert names.count("dependency_down") == names.count("dependency_back") == 2


def test_ci_com_falha_leva_o_log_e_nao_gasta_rodada(make: Make) -> None:
    world = make(ci_script=["failed"])
    run = world.execute()
    assert run.state is RunState.DELIVERED and (run.round_no, run.rounds_used) == (2, 1)
    assert "erro na linha 3" in world.started("build")[1]["prompt"]


def test_ci_que_nunca_comeca_pergunta_a_pessoa(make: Make) -> None:
    world = make(ci_script=["missing"])
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    (question,) = world.person.open_decisions(world.run_id)
    assert "`factory`" in question.context


def test_falha_de_check_de_fora_para_na_pessoa_e_nao_volta_ao_developer(make: Make) -> None:
    world = make(ci_script=["external"])
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert len(world.started("build")) == 1 and world.started("review") == []
    (question,) = world.person.open_decisions(world.run_id)
    assert question.options == ("tentar de novo", "mudar o plano", "encerrar")
    for expected in ("GitGuardian Security Checks", GUARD_LINK, *(f'"{option}"' for option in question.options)):
        assert expected in question.context


def test_tentar_de_novo_com_a_falha_ainda_la_pergunta_outra_vez(make: Make) -> None:
    world = make(ci_script=["external"])
    asked = set()
    for _ in range(3):
        world.execute()
        assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
        asked.add(world.person.open_decisions(world.run_id)[0].decision_id)
        world.decide("tentar de novo")
    assert len(asked) == 3
    world.execute()
    assert world.run.round_no == 1 and world.run.rounds_used == 0
    assert len(world.started("build")) == 1 and world.started("review") == []
    assert len(world.disk.effects("push")) == 1 and world.disk.effects("merge") == []


def test_tentar_de_novo_com_a_falha_resolvida_segue(make: Make) -> None:
    world = make(ci_script=["external"])
    world.execute()
    world.decide("tentar de novo")
    world.disk.change(ci_now="passed")
    run = world.execute()
    assert run.state is RunState.DELIVERED, run.state_reason
    assert (run.round_no, run.rounds_used, len(world.started("build"))) == (1, 1, 1)


@pytest.mark.parametrize(("option", "state"), [("encerrar", RunState.NOT_DELIVERED), ("mudar o plano", RunState.DRAFT)])
def test_check_de_fora_com_problema_real(make: Make, option: str, state: RunState) -> None:
    world = make(ci_script=["external"])
    world.execute()
    world.decide(option)
    assert world.execute().state is state
    assert world.disk.effects("merge") == []


def test_falha_dos_dois_volta_ao_developer_so_com_a_do_projeto(make: Make) -> None:
    world = make(ci_script=["both"])
    run = world.execute()
    assert run.state is RunState.DELIVERED and (run.round_no, run.rounds_used) == (2, 1)
    prompt = world.started("build")[1]["prompt"]
    assert "O CI falhou em: factory." in prompt and "erro na linha 3" in prompt
    assert "GitGuardian" not in prompt


# --------------------------------------------------------------------------- verificação


def test_inconclusivo_chama_o_advisor_e_refaz_so_quem_faltou(make: Make) -> None:
    world = make(script={"tester-factory": ["inconclusive"], "advisor-factory": ["retry_step"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.rounds_used == 1
    assert (len(world.started("review")), len(world.started("test"))) == (1, 2)
    assert world.rows("SELECT outcome FROM advice") == [("executed",)]


def test_inconclusivo_de_novo_no_mesmo_commit_vai_a_pessoa(make: Make) -> None:
    script = {"tester-factory": ["inconclusive", "inconclusive"], "advisor-factory": ["retry_step", "retry_step"]}
    world = make(script=script)
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert len(world.started("advise")) == 1 and world.disk.effects("merge") == []


def test_recomendacao_proibida_e_gravada_e_vai_a_pessoa(make: Make) -> None:
    world = make(script={"tester-factory": ["inconclusive"], "advisor-factory": ["merge_now"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert world.rows("SELECT outcome FROM advice") == [("refused_forbidden",)]
    assert world.disk.effects("merge") == []


def test_veredito_invalido_repete_e_na_segunda_falha_chama_o_advisor(make: Make) -> None:
    world = make(script={"reviewer-factory": ["talvez", "nothing"], "advisor-factory": ["retry_step"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.rounds_used == 1
    assert len(world.started("review")) == 3 and len(world.started("test")) == 1
    assert world.rows("SELECT count(*) FROM verdicts WHERE status = 'invalid'") == [(2,)]


def test_veredito_que_nunca_vale_nao_aprova(make: Make) -> None:
    world = make(script={"security-factory": ["nothing"] * 9, "advisor-factory": ["retry_step"] * 9})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert len(world.started("security")) == 3 and world.disk.effects("merge") == []


def test_verificador_que_trava_e_fechado_no_tempo_maximo(make: Make) -> None:
    world = make(script={"reviewer-factory": ["hang"]})
    assert world.execute().state is RunState.DELIVERED
    assert len(world.started("review")) == 2
    assert world.rows("SELECT status FROM steps WHERE name = 'review'") == [("invalid",), ("done",)]


def test_sessao_em_alerta_pergunta_e_o_aceite_vale_para_ela(make: Make) -> None:
    world = make(script={"security-factory": ["needs_person", "needs_person"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.SESSION_ALERT)
    assert world.disk.effects("merge") == []
    world.decide("aceitar o alerta")
    assert world.execute().state is RunState.DELIVERED
    assert (len(world.started("review")), len(world.started("security"))) == (1, 2)


def test_manipulacao_fecha_todos_na_hora_e_nada_aprova(make: Make) -> None:
    world = make(script={"security-factory": ["stop", "stop"], "reviewer-factory": ["hang"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.SECURITY_STOP)
    assert world.disk.read()["terminals"] == {} and world.disk.effects("merge") == []
    world.decide("verificar de novo")
    world.execute()
    assert state_of(world) == waiting(DecisionKind.SECURITY_STOP)
    world.decide("encerrar")
    assert world.execute().state is RunState.NOT_DELIVERED


def test_teste_de_fuga_com_falha_impede_o_agente(make: Make) -> None:
    world = make(leaks={"reviewer-factory": 1})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.ISOLATION_FAILED)
    assert world.started("review") == []
    world.decide("tentar de novo")
    assert world.execute().state is RunState.DELIVERED


def test_teste_de_fuga_conta_no_tempo_de_agente(make: Make) -> None:
    world = make()
    world.execute()
    rows = world.rows("SELECT count(*), sum(agent_ms) FROM measurements WHERE specialist = 'isolation_test'")
    assert rows == [(4, 4000)]


# --------------------------------------------------------------------------- developer


def test_developer_parado_recebe_um_lembrete(make: Make) -> None:
    world = make(script={"developer-factory": ["silent", "work"]})
    assert world.execute().state is RunState.DELIVERED
    assert len(world.disk.effects("agent_message")) == 1


def test_developer_que_falha_duas_vezes_chama_o_advisor(make: Make) -> None:
    script = {"developer-factory": ["noop", "noop", "work"], "advisor-factory": ["restart_with_handoff"]}
    world = make(script=script)
    assert world.execute().state is RunState.DELIVERED
    starts = world.started("build")
    assert len(starts) == 3 and [item["resume"] for item in starts] == [False, True, False]
    assert "sem nenhum commit novo" in starts[1]["prompt"] and "Faça assim." in starts[2]["prompt"]


def test_pausa_do_advisor_so_termina_com_a_pessoa(make: Make) -> None:
    world = make(script={"developer-factory": ["noop", "noop", "work"], "advisor-factory": ["pause"]})
    world.max_sleeps = 300
    assert world.execute().state is RunState.PAUSED
    world.person.post(world.run_id, InboxKind.RESUME, {})
    assert world.execute().state is RunState.DELIVERED


def test_developer_bloqueado_vai_ao_advisor_e_a_pessoa(make: Make) -> None:
    world = make(script={"developer-factory": ["blocked"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.UNFORESEEN)
    assert len(world.started("advise")) == 1
    world.decide("tentar de novo", comment="use a outra biblioteca")
    assert world.execute().state is RunState.DELIVERED
    assert "use a outra biblioteca" in world.started("build")[-1]["prompt"]


def test_ponto_critico_para_e_continua_com_a_resposta(make: Make) -> None:
    world = make(script={"developer-factory": ["critical_point"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.CRITICAL_POINT)
    world.decide("continuar", comment="pode seguir pelo caminho B")
    assert world.execute().state is RunState.DELIVERED
    assert "caminho B" in world.started("build")[1]["prompt"]


def test_developer_travado_e_fechado_em_60_minutos(make: Make) -> None:
    world = make(script={"developer-factory": ["hang"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED
    assert 3600 < (run.updated_at - run.created_at).total_seconds() < 3600 + 900


def test_agente_morto_com_turno_aberto_retoma_sem_esperar_o_limite(make: Make) -> None:
    world = make(script={"developer-factory": ["die"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED
    assert (run.updated_at - run.created_at).total_seconds() < 600
    first, second = world.started("build")
    assert first["session"] == second["session"] and second["resume"]


def test_texto_da_pessoa_no_terminal_marca_a_etapa(make: Make) -> None:
    world = make(script={"developer-factory": ["person+work"]})
    assert world.execute().state is RunState.DELIVERED
    rows = world.rows("SELECT name, person_intervened FROM steps WHERE role IS NOT NULL ORDER BY rowid")
    assert dict(rows) == {"build": 1, "review": 0, "test": 0, "security": 0}
    assert [e["name"] for e in world.disk.effects("exported")].count("person_intervened") == 1


def test_recado_da_pessoa_chega_com_o_agente_parado(make: Make) -> None:
    world = make(script={"developer-factory": ["silent", "work"]})
    step_id = f"{world.run_id}/build/1/1/main"
    world.person.post(world.run_id, InboxKind.MESSAGE, {"step_id": step_id, "message": "o nome é outro"})
    assert world.execute().state is RunState.DELIVERED
    (sent,) = world.disk.effects("agent_message")
    assert sent["text"] == "o nome é outro"
    assert world.rows("SELECT max(person_intervened) FROM steps") == [(0,)]


# --------------------------------------------------------------------------- acessos


def test_acesso_liberado_entra_na_configuracao_ao_retomar(make: Make) -> None:
    world = make(script={"developer-factory": ["ask:registry:registro.example.org", "work"]})
    world.execute()
    assert state_of(world) == waiting(DecisionKind.ACCESS)
    assert world.disk.read()["terminals"] == {}
    world.decide("liberar")
    assert world.execute().state is RunState.DELIVERED
    config = (world.folder / "config" / "build-1-1-main" / "task.json").read_text()
    assert "registro.example.org" in config
    assert "liberou" in world.started("build")[1]["prompt"]


def test_acesso_negado_pela_pessoa_nao_entra(make: Make) -> None:
    world = make(script={"developer-factory": ["ask:registry:registro.example.org", "work"]})
    world.execute()
    world.decide("negar")
    assert world.execute().state is RunState.DELIVERED
    assert world.rows("SELECT status FROM access_requests") == [("denied_by_person",)]
    config = (world.folder / "config" / "build-1-1-main" / "task.json").read_text()
    assert '"extra_access": []' in config


@pytest.mark.parametrize(("target", "status"), [("proibido", "denied_by_rule"), ("pypi.org", "granted_by_rule")])
def test_regra_responde_sem_incomodar_a_pessoa(make: Make, target: str, status: str) -> None:
    world = make(script={"developer-factory": [f"ask:registry:{target}", "work"]})
    assert world.execute().state is RunState.DELIVERED
    assert world.rows("SELECT status FROM access_requests") == [(status,)]
    assert world.rows("SELECT count(*) FROM decisions WHERE kind = 'access'") == [(0,)]


# --------------------------------------------------------------------------- pausas, quedas e cancelamento


def test_pausa_da_pessoa_fecha_os_agentes_e_so_ela_retoma(make: Make) -> None:
    world = make(script={"developer-factory": ["hang"]})
    world.max_sleeps = 200
    world.person.post(world.run_id, InboxKind.PAUSE, {})  # chega antes do começo: ainda é rascunho
    world.before_sleep = lambda: world.sleeps == 3 and world.person.post(world.run_id, InboxKind.PAUSE, {})  # type: ignore[assignment,return-value]
    assert world.execute().state is RunState.PAUSED
    assert world.disk.read()["terminals"] == {}
    world.before_sleep = lambda: None
    world.person.post(world.run_id, InboxKind.RESUME, {})
    assert world.execute().state is RunState.DELIVERED
    first, second = world.started("build")
    assert first["session"] == second["session"]


def test_cancelar_fecha_tudo_e_deixa_o_pr_aberto(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    decision = world.person.open_cancel_decision(world.run_id)
    world.answer(decision.decision_id, decision.subject_sha256, decision.options[0])
    assert world.execute().state is RunState.CANCELLED
    assert world.disk.read()["prs"][0]["open"] and world.disk.read()["terminals"] == {}


def back_after(world: World, name: str, sleeps: int) -> None:
    def hook() -> None:
        if world.sleeps == sleeps:
            world.disk.change(**{name: False})

    world.before_sleep = hook


@pytest.mark.parametrize("name", ["orca_down", "github_down"])
def test_dependencia_fora_pausa_e_volta_sozinha(make: Make, name: str) -> None:
    world = make(**{name: True})
    back_after(world, name, 90)
    assert world.execute().state is RunState.DELIVERED
    names = [event["name"] for event in world.disk.effects("exported")]
    assert names.count("dependency_down") == 1


def test_cota_esgotada_pausa_e_retoma_a_mesma_conversa(make: Make) -> None:
    world = make(script={"developer-factory": ["quota"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED
    assert (run.updated_at - run.created_at).total_seconds() > 900
    first, second = world.started("build")
    assert first["session"] == second["session"]


def test_historico_fora_do_ar_nao_para_o_run_e_a_fila_fica(make: Make) -> None:
    world = make(history_down=True)
    assert world.execute().state is RunState.DELIVERED
    assert len(world.registry.unexported_events(1000)) > 10


# --------------------------------------------------------------------------- entrega


def test_entrega_que_falha_volta_a_versao_anterior_e_nao_mescla_a_reversao(make: Make) -> None:
    world = make(good="e" * 40, installed="e" * 40, bad_deliveries=1)
    record = world.disk.home / "deliveries" / "dono__projeto.json"
    record.parent.mkdir()
    record.write_text('{"sha": "' + "e" * 40 + '", "previous": null}')
    world.execute()
    assert state_of(world) == waiting(DecisionKind.DELIVERY_FAILED)
    state = world.disk.read()
    assert state["installed"] == "e" * 40
    original, revert = state["prs"]
    assert original["merged"] and revert["open"] and not revert["merged"]
    undone = state["commits"][state["branches"][revert["branch"]]]["files"]
    assert undone["app.py"] == "um"
    assert "explica" in world.person.open_decisions(world.run_id)[0].context
    world.decide("tentar de novo")
    assert world.execute().state is RunState.DELIVERED
    assert world.disk.read()["installed"] == original["merge_sha"]
    assert len(world.disk.read()["prs"]) == 2
