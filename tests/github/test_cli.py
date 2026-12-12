from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest
from github_samples import GREEN, PROJECT, FakeGitHub, commit, git

from factory.contracts import (
    CiState,
    MergeOutcome,
    PermanentError,
    ShaPair,
    StaleShaError,
    TransientError,
    UnknownOutcomeError,
)

BRANCH = "factory/run-1"


def _published(hub: FakeGitHub, files: dict[str, str | None] | None = None) -> tuple[Path, str, int]:
    """Worktree com um commit, já publicado em um PR."""
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, files or {"novo.py": "x = 1\n"})
    client = hub.client()
    client.push(PROJECT, worktree, sha, BRANCH)
    return worktree, sha, client.open_pr(PROJECT, BRANCH, "main", "título", "corpo").number


# --------------------------------------------------------------------------- leitura


def test_branch_que_nao_existe_e_none(hub: FakeGitHub) -> None:
    assert hub.client().branch_head(PROJECT, "main") == hub.base
    assert hub.client().branch_head(PROJECT, "nada") is None


def test_leitura_repete_e_depois_desiste(hub: FakeGitHub) -> None:
    hub.fail({"match": "git/ref", "stderr": "HTTP 502", "times": 2})
    assert hub.client().branch_head(PROJECT, "main") == hub.base
    hub.fail({"match": "git/ref", "stderr": "error connecting to api.github.com", "times": 9})
    with pytest.raises(TransientError):
        hub.client().branch_head(PROJECT, "main")
    assert len(hub.calls()) == 6


def test_falta_de_permissao_nao_repete(hub: FakeGitHub) -> None:
    hub.fail({"match": "git/ref", "stderr": "gh: Forbidden SEGREDO (HTTP 403)", "times": 9})
    with pytest.raises(PermanentError) as caught:
        hub.client().branch_head(PROJECT, "main")
    assert "SEGREDO" not in str(caught.value)
    assert len(hub.calls()) == 1


@pytest.mark.parametrize("project", ["../x", "a/b/c", "a/..", "a", "a/b?x=1", "a/b\n"])
def test_projeto_fora_do_formato(hub: FakeGitHub, project: str) -> None:
    with pytest.raises(PermanentError):
        hub.client().branch_head(project, "main")


@pytest.mark.parametrize("branch", ["-x", "a..b", "a b", "a/", "/a", "a.lock", "a:b", "a@{1}", "a\n"])
def test_branch_fora_do_formato(hub: FakeGitHub, branch: str) -> None:
    with pytest.raises(PermanentError):
        hub.client().branch_head(PROJECT, branch)


def test_conta_desconectada_aparece(hub: FakeGitHub) -> None:
    assert list(hub.client().auth_problems()) == []
    hub.change(logged_out=True)
    assert len(hub.client().auth_problems()) == 1


# --------------------------------------------------------------------------- push


def test_push_cria_a_branch_e_repetir_nao_faz_nada(hub: FakeGitHub) -> None:
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, {"novo.py": "x"})
    for _ in range(2):
        hub.client().push(PROJECT, worktree, sha, BRANCH)
        assert git(hub.remote, "rev-parse", BRANCH) == sha


def test_push_nao_roda_hook_nem_configuracao_do_worktree(hub: FakeGitHub, tmp_path: Path) -> None:
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, {"novo.py": "x"})
    trap = tmp_path / "executou"
    hooks = hub.clone / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("pre-push", "reference-transaction", "post-merge", "pre-commit", "post-checkout"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {trap}\n")
        (hooks / name).chmod(0o755)
    for key in ("core.fsmonitor", "core.sshCommand", "credential.helper", "core.alternateRefsCommand"):
        git(hub.clone, "config", key, f"!touch {trap}" if key == "credential.helper" else f"touch {trap}")
    git(hub.clone, "config", "protocol.ext.allow", "always")
    git(hub.clone, "config", f"url.ext::sh -c touch% {trap} #.insteadOf", str(hub.home / "mirrors"))
    with pytest.raises(PermanentError):  # o endereço do espelho foi trocado: recusa, sem executar nada
        hub.client().push(PROJECT, worktree, sha, BRANCH)
    git(hub.clone, "config", "--unset-all", f"url.ext::sh -c touch% {trap} #.insteadOf")
    hub.client().push(PROJECT, worktree, sha, BRANCH)
    assert not trap.exists()
    assert git(hub.remote, "rev-parse", BRANCH) == sha


def test_push_nunca_apaga_commit_que_esta_no_github(hub: FakeGitHub) -> None:
    worktree, sha, _ = _published(hub)
    other = hub.worktree("pessoa", sha)
    theirs = commit(other, {"dela.py": "y"})
    git(other, "push", "--quiet", str(hub.remote), f"{theirs}:refs/heads/{BRANCH}")
    mine = commit(worktree, {"meu.py": "z"})
    with pytest.raises(StaleShaError):
        hub.client().push(PROJECT, worktree, mine, BRANCH)
    assert git(hub.remote, "rev-parse", BRANCH) == theirs
    assert git(worktree, "rev-parse", f"refs/factory/{BRANCH}") == theirs  # pronto para juntar, sem rede


def test_push_nao_escreve_na_base_mas_traz_a_ponta_dela(hub: FakeGitHub, tmp_path: Path) -> None:
    other = tmp_path / "outro"
    git(tmp_path, "clone", "--quiet", str(hub.remote), str(other))
    tip = commit(other, {"base.py": "b"})
    git(other, "push", "--quiet", "origin", "main")
    hub.client().push(PROJECT, hub.clone, tip, "main")
    assert git(hub.clone, "rev-parse", "refs/factory/main") == tip
    local = commit(hub.clone, {"local.py": "l"})
    with pytest.raises(StaleShaError):
        hub.client().push(PROJECT, hub.clone, local, "main")
    assert git(hub.remote, "rev-parse", "main") == tip


def test_push_recusado_e_sem_resposta(hub: FakeGitHub) -> None:
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, {"novo.py": "x"})
    hook = hub.remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(PermanentError):
        hub.client().push(PROJECT, worktree, sha, BRANCH)


def test_a_credencial_nao_fica_no_espelho(hub: FakeGitHub) -> None:
    _published(hub)
    config = (hub.home / "mirrors" / "dono__projeto.git" / "config").read_text()
    assert "credential" not in config and "remote" not in config


# --------------------------------------------------------------------------- pull request


def test_achar_pr_em_qualquer_estado(hub: FakeGitHub) -> None:
    client = hub.client()
    assert client.find_pr(PROJECT, BRANCH) is None
    _, sha, number = _published(hub)
    found = client.find_pr(PROJECT, BRANCH)
    assert found is not None and (found.number, found.open, found.shas) == (number, True, ShaPair(sha, hub.base))
    client.merge(PROJECT, number, found.shas)
    merged = client.find_pr(PROJECT, BRANCH)
    assert merged is not None and (merged.open, merged.merged) == (False, True)
    assert merged.merge_sha == git(hub.remote, "rev-parse", "main")


def test_abrir_pr_sem_resposta_nao_diz_que_nada_mudou(hub: FakeGitHub) -> None:
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, {"novo.py": "x"})
    client = hub.client()
    client.push(PROJECT, worktree, sha, BRANCH)
    hub.fail({"match": "POST .*/pulls$", "stderr": "unexpected EOF", "after": True})
    with pytest.raises(UnknownOutcomeError):
        client.open_pr(PROJECT, BRANCH, "main", "t", "c")
    assert client.find_pr(PROJECT, BRANCH) is not None


def test_abrir_pr_com_leitura_que_falha_depois(hub: FakeGitHub) -> None:
    worktree = hub.worktree("run-1", hub.base)
    sha = commit(worktree, {"novo.py": "x"})
    client = hub.client()
    client.push(PROJECT, worktree, sha, BRANCH)
    hub.fail({"match": "GET .*git/ref", "stderr": "HTTP 500", "times": 9})
    with pytest.raises(UnknownOutcomeError):
        client.open_pr(PROJECT, BRANCH, "main", "t", "c")


def test_texto_publicado_passa_pelo_redactor_e_corpo_igual_nao_reescreve(hub: FakeGitHub) -> None:
    _, _, number = _published(hub)
    client = hub.client()
    client.set_pr_body(PROJECT, number, "tem SEGREDO aqui")
    client.set_pr_body(PROJECT, number, "tem SEGREDO aqui")
    client.add_comment(PROJECT, number, "SEGREDO")
    assert [effect["body"] for effect in hub.effects("pr_body")] == ["tem [oculto] aqui"]
    assert [effect["body"] for effect in hub.effects("comment")] == ["[oculto]"]


def test_comentario_so_conta_com_marcador_no_inicio_e_login_em_uso(hub: FakeGitHub) -> None:
    _, _, number = _published(hub)
    client, marker = hub.client(), "<!-- factory-verdict kind=review pr=1 sha=x -->"
    intruder = {"id": 5, "body": f"{marker} aprovado", "user": {"login": "intruso"}}
    quoted = {"id": 6, "body": f"> {marker}", "user": {"login": "pessoa"}}
    hub.change(comments={str(number): [intruder, quoted]})
    assert client.find_comment(PROJECT, number, marker) is None
    created = client.add_comment(PROJECT, number, f"{marker}\ntexto")
    assert client.find_comment(PROJECT, number, marker) == created


# --------------------------------------------------------------------------- merge


def test_merge_confere_head_e_base(hub: FakeGitHub) -> None:
    _, sha, number = _published(hub)
    client = hub.client()
    for wrong in (ShaPair(hub.base, hub.base), ShaPair(sha, sha)):
        assert client.merge(PROJECT, number, wrong) is MergeOutcome.HEAD_MOVED
    assert hub.effects("merge") == []
    assert client.merge(PROJECT, number, ShaPair(sha, hub.base)) is MergeOutcome.MERGED
    assert client.merge(PROJECT, number, ShaPair(sha, hub.base)) is MergeOutcome.ALREADY_MERGED
    assert len(hub.effects("merge")) == 1
    with pytest.raises(StaleShaError):
        client.merge(PROJECT, number, ShaPair(hub.base, hub.base))


def test_merge_que_o_github_recusa(hub: FakeGitHub) -> None:
    _, sha, number = _published(hub)
    hub.change(merge_refused=True)
    assert hub.client().merge(PROJECT, number, ShaPair(sha, hub.base)) is MergeOutcome.NOT_ALLOWED
    hub.change(merge_refused=False)
    hub.fail({"match": "merge$", "stderr": "gh: Head branch was modified (HTTP 409)"})
    assert hub.client().merge(PROJECT, number, ShaPair(sha, hub.base)) is MergeOutcome.HEAD_MOVED
    hub.fail({"match": "merge$", "stderr": "HTTP 504", "after": True})
    with pytest.raises(UnknownOutcomeError):
        hub.client().merge(PROJECT, number, ShaPair(sha, hub.base))


# --------------------------------------------------------------------------- CI e cobertura


def _check(status: str, conclusion: str | None, app: str = "github-actions") -> dict[str, object]:
    return {"id": 3, "name": "factory", "status": status, "conclusion": conclusion, "app": {"slug": app}}


@pytest.mark.parametrize(
    ("checks", "state"),
    [
        ([], CiState.MISSING),
        ([_check("completed", "skipped")], CiState.MISSING),
        ([_check("in_progress", None)], CiState.PENDING),
        ([_check("completed", "success")], CiState.PASSED),
        ([_check("completed", "success"), _check("completed", "failure")], CiState.FAILED),
        ([_check("completed", "cancelled")], CiState.FAILED),
        ([_check("completed", "timed_out"), _check("queued", None)], CiState.PENDING),
    ],
)
def test_situacao_do_ci(hub: FakeGitHub, tmp_path: Path, checks: list[object], state: CiState) -> None:
    hub.change(checks={"*": checks})
    assert hub.client().ci(PROJECT, hub.base, tmp_path / "logs").state is state


def test_log_do_ci_sai_sem_segredo_e_com_nome_neutro(hub: FakeGitHub, tmp_path: Path) -> None:
    hub.change(checks={"*": [{**_check("completed", "failure"), "name": "../../x"}]}, log="erro SEGREDO\n")
    result = hub.client().ci(PROJECT, hub.base, tmp_path / "logs")
    assert [path.name for path in result.log_paths] == ["ci-1.log"]
    assert result.log_paths[0].read_text() == "erro [oculto]\n"


def _artifact(hub: FakeGitHub, sha: str, members: dict[str, bytes]) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    (hub.root / "artifact-9.zip").write_bytes(buffer.getvalue())
    entry = {"id": 9, "name": "coverage-json", "expired": False, "size_in_bytes": len(buffer.getvalue())}
    hub.change(artifacts=[{**entry, "workflow_run": {"head_sha": sha}}])


def test_cobertura_mostra_so_linhas_novas(hub: FakeGitHub, tmp_path: Path) -> None:
    content = "um\nnova\n++ falsa\ntres\nfim\n"
    _, sha, _ = _published(hub, {"app.py": content, "ação.py": "a\nb\n"})
    report = {"files": {name: {"missing_lines": [1, 2, 5]} for name in ("app.py", "ação.py", "velho.py")}}
    _artifact(hub, sha, {"coverage.json": json.dumps(report).encode()})
    found = hub.client().coverage(PROJECT, ShaPair(sha, hub.base), tmp_path / "out")
    assert found.available and found.sha == sha
    assert dict(found.uncovered_new_lines) == {"app.py": (2, 5), "ação.py": (1, 2)}


@pytest.mark.parametrize(
    "members",
    [
        {"outro.json": b"{}"},
        {"../coverage.json": b"{}"},
        {"coverage.json": b"nao e json"},
        {"coverage.json": b'{"files": []}'},
        {"coverage.json": b'{"files": {"a": {"missing_lines": ["1"]}}}'},
        {"coverage.json": b"[" * 100_000},
    ],
)
def test_cobertura_ilegivel_e_indisponivel(hub: FakeGitHub, tmp_path: Path, members: dict[str, bytes]) -> None:
    _, sha, _ = _published(hub)
    _artifact(hub, sha, members)
    report = hub.client().coverage(PROJECT, ShaPair(sha, hub.base), tmp_path / "out")
    assert (report.available, dict(report.uncovered_new_lines)) == (False, {})


def test_cobertura_de_outro_sha_ou_com_zip_bomba(
    hub: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sha, _ = _published(hub)
    good = {"coverage.json": b'{"files": {}}' + b" " * 5000}
    _artifact(hub, hub.base, good)
    assert not hub.client().coverage(PROJECT, ShaPair(sha, hub.base), tmp_path / "out").available
    _artifact(hub, sha, good)
    monkeypatch.setattr("factory.github.cli.MAX_COVERAGE_BYTES", 1000)
    assert not hub.client().coverage(PROJECT, ShaPair(sha, hub.base), tmp_path / "out").available


# --------------------------------------------------------------------------- cópia do PR como dado


def test_copia_do_pr_guarda_diff_texto_e_arquivos(hub: FakeGitHub, tmp_path: Path) -> None:
    files = {"app.py": None, "src/novo.py": "x = 1\n", "ação.txt": "olá\n", ".claude/settings.json": "{}"}
    _, sha, number = _published(hub, files)
    out = tmp_path / "x" / "pr"
    for _ in range(2):  # repetir refaz a pasta
        paths = hub.client().snapshot_pr(PROJECT, number, sha, out)
    assert sorted(paths) == sorted(files)
    assert (out / "files/src/novo.py").read_text() == "x = 1\n"
    assert not (out / "files/app.py").exists()
    assert (out / "pr.md").read_text() == "# título\n\ncorpo\n"
    assert "+x = 1" in (out / "pr.diff").read_text()


def test_link_simbolico_nao_e_seguido_nem_criado(hub: FakeGitHub, tmp_path: Path) -> None:
    worktree = hub.worktree("run-1", hub.base)
    (worktree / "link").symlink_to("/etc/hosts")
    (worktree / "pasta").symlink_to("/etc")
    sha = commit(worktree, {"a.sh": "#!/bin/sh\n"})
    client = hub.client()
    client.push(PROJECT, worktree, sha, BRANCH)
    number = client.open_pr(PROJECT, BRANCH, "main", "t", "c").number
    client.snapshot_pr(PROJECT, number, sha, tmp_path / "pr")
    for name in ("link", "pasta"):
        copied = tmp_path / "pr" / "files" / name
        assert copied.is_dir() and not copied.is_symlink() and list(copied.iterdir()) == []
    assert stat.S_IMODE((tmp_path / "pr/files/a.sh").stat().st_mode) & 0o111 == 0


def test_sha_que_mudou_nao_gera_copia(hub: FakeGitHub, tmp_path: Path) -> None:
    worktree, sha, number = _published(hub)
    new = commit(worktree, {"novo.py": "y"})
    hub.client().push(PROJECT, worktree, new, BRANCH)
    with pytest.raises(StaleShaError):
        hub.client().snapshot_pr(PROJECT, number, sha, tmp_path / "pr")
    assert not (tmp_path / "pr").exists()


def _hostile(hub: FakeGitHub, names: list[str]) -> tuple[str, int]:
    """Commit montado sem o disco, porque o Mac não aceita alguns destes nomes."""
    blob = git(hub.clone, "hash-object", "-w", "app.py")
    rows = "".join(f"100644 {blob}\t{name}\0" for name in names)
    env = {**os.environ, "GIT_INDEX_FILE": str(hub.root / "index")}
    plumbing = ["git", "-C", str(hub.clone), "-c", "core.protectHFS=false"]
    subprocess.run([*plumbing, "update-index", "-z", "--index-info"], input=rows.encode(), env=env, check=True)
    tree = subprocess.run([*plumbing, "write-tree"], capture_output=True, text=True, env=env, check=True).stdout
    sha = git(hub.clone, "commit-tree", tree.strip(), "-p", hub.base, "-m", "hostil")
    git(hub.clone, "push", "--quiet", str(hub.remote), f"{sha}:refs/heads/{BRANCH}")
    return sha, hub.client().open_pr(PROJECT, BRANCH, "main", "t", "c").number


@pytest.mark.parametrize(
    "names",
    [
        ["a\nb.py"],
        ["a\\b.py"],
        ["a‮b.py"],
        ["Novo.py", "novo.py"],
        ["café.py", "café.py"],
        ["SRC/a.py", "src/b.py"],
        ["src", "SRC/b.py"],
        ["x" * 401],
    ],
)
def test_nome_hostil_e_recusado(hub: FakeGitHub, tmp_path: Path, names: list[str]) -> None:
    sha, number = _hostile(hub, names)
    with pytest.raises(PermanentError):
        hub.client().snapshot_pr(PROJECT, number, sha, tmp_path / "pr")
    assert not (tmp_path / "pr").exists()


@pytest.mark.parametrize(("limit", "value"), [("MAX_FILES", 1), ("MAX_FILE_BYTES", 3), ("MAX_TOTAL_BYTES", 10)])
def test_pr_grande_demais(
    hub: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, value: int
) -> None:
    _, sha, number = _published(hub, {"a.py": "aaaa", "b.py": "bbbb"})
    monkeypatch.setattr(f"factory.github.cli.{limit}", value)
    with pytest.raises(PermanentError):
        hub.client().snapshot_pr(PROJECT, number, sha, tmp_path / "pr")


# --------------------------------------------------------------------------- configuração do repositório


def test_configurar_e_idempotente(hub: FakeGitHub) -> None:
    hub.change(repo={"allow_squash_merge": False})
    for _ in range(2):
        assert list(hub.client().configure_repository(PROJECT, "main", "factory")) == []
    assert [effect["kind"] for effect in hub.effects()] == ["repo", "protection"]
    assert hub.state()["protection"]["required_status_checks"] == {"strict": True, "contexts": ["factory"]}


def test_configurar_preserva_a_protecao_da_pessoa(hub: FakeGitHub) -> None:
    hub.change(protection={"required_status_checks": {"strict": False, "contexts": ["lint"]}, "outra": 1})
    assert list(hub.client().configure_repository(PROJECT, "main", "factory")) == []
    saved = hub.state()["protection"]
    assert saved == {"required_status_checks": {"strict": True, "contexts": ["lint", "factory"]}, "outra": 1}


def test_configurar_diz_o_que_nao_conseguiu(hub: FakeGitHub) -> None:
    hub.change(no_protection=True)
    pending = hub.client().configure_repository(PROJECT, "main", "factory")
    assert len(pending) == 1 and "main" in pending[0]


def test_lista_verde_padrao_passa(hub: FakeGitHub, tmp_path: Path) -> None:
    assert GREEN[0]["conclusion"] == "success"
    assert hub.client().ci(PROJECT, hub.base, tmp_path).state is CiState.PASSED
