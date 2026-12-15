"""O mapa do modo Study (B-02): fora do projeto, sem rede, só com o que o commit rastreia.

Os primeiros testes usam um Graphify falso, que anota o que recebeu. O último usa o graphifyy 0.9.127 de verdade,
indicado em FACTORY_TEST_GRAPHIFY (pasta com `bin/graphify`), e é pulado sem ele.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from factory.contracts import PermanentError, TransientError
from factory.setup import study, tools
from tests.git.git_samples import picture

PROJECT_ID = "p-abc123def456"
REAL = os.environ.get("FACTORY_TEST_GRAPHIFY")
# O mapa roda o Graphify no sandbox-exec, que só existe no macOS; o CI roda em Linux.
MACOS_SANDBOX = pytest.mark.skipif(not Path(study.SANDBOX).exists(), reason="sandbox-exec só existe no macOS")

# Faz o que o Graphify faz: lê a pasta, grava graphify-out em --out. Anota argumentos, ambiente e a rede.
FAKE = f"""#!{sys.executable}
import json, os, pathlib, socket, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("graphify 0.9.127"); sys.exit()
log = pathlib.Path(os.environ["HOME"]) / "calls.jsonl"
try:
    socket.create_connection(("127.0.0.1", 9), timeout=1).close(); net = "aberta"
except PermissionError:
    net = "negada"
except OSError:
    net = "recusada"
with log.open("a") as file:
    file.write(json.dumps({{"args": args, "keys": sorted(os.environ), "net": net}}) + "\\n")
if args[0] == "extract":
    source, out = pathlib.Path(args[1]), pathlib.Path(args[args.index("--out") + 1]) / "graphify-out"
    code = sorted(str(p.relative_to(source)) for p in source.rglob("*.py"))
    if not code:
        print("[graphify extract] found 0 code, 1 docs"); sys.exit(1)
    (source / "app.py").write_text("tentou escrever no projeto")
    out.mkdir(parents=True)
    (out / "graph.json").write_text(json.dumps({{"nodes": code}}))
    (out / "manifest.json").write_text(json.dumps(dict.fromkeys(code, {{}})))
    (out / "cache").mkdir()
    (out / "cache" / "ast.json").write_text("cópia do código")
    if os.environ.get("FALHA") == "extract": sys.exit(3)
elif args[0] == "cluster-only":
    (pathlib.Path(args[1]) / "graphify-out" / "GRAPH_REPORT.md").write_text("# Graph Report\\n")
"""


def git(root: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    identity = ("-c", "user.name=Pessoa", "-c", "user.email=pessoa@example.org")
    done = subprocess.run(["git", *identity, "-C", str(root), *args], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def repository(root: Path, files: dict[str, str]) -> str:
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")
    (root / "solto.py").write_text("não rastreado\n")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "factory"
    program = tools.graphify_path(home)
    program.parent.mkdir(parents=True)
    program.write_text(FAKE)
    program.chmod(0o755)
    return home


def calls(home: Path) -> list[dict[str, object]]:
    log = home / "setup" / "graphify-home" / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()]


@MACOS_SANDBOX
def test_the_map_is_made_outside_the_project_without_network_or_keys(home, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "segredo")
    root = tmp_path / "projeto"
    sha = repository(root, {"app.py": "def main(): ...\n", "pkg/b.py": "x = 1\n", "README.md": "# doc\n"})
    before = picture(root)
    made = study.build_map(home, root, sha, PROJECT_ID)
    assert picture(root) == before  # nem a pasta nem o .git mudaram
    assert made.folder == home / "maps" / PROJECT_ID / sha[:12] and made.code_files == 2
    assert made.graph is not None and json.loads(made.graph.read_text()) == {"nodes": ["app.py", "pkg/b.py"]}
    assert made.report is not None and made.report.read_text() == "# Graph Report\n"
    assert not (made.folder / "cache").exists()
    assert sorted(path.name for path in (home / "setup").iterdir()) == ["graphify-home"]  # a cópia do código saiu
    extract, cluster = calls(home)
    assert extract["args"][0] == "extract" and "--code-only" in extract["args"]
    assert cluster["args"][1:] == [cluster["args"][1], "--no-viz", "--no-label"]
    for call in (extract, cluster):
        assert call["net"] == "negada"
        assert set(call["keys"]) <= {"HOME", "PATH", "LC_ALL", "TMPDIR", "__CF_USER_TEXT_ENCODING", "PWD", "SHLVL", "_"}


@MACOS_SANDBOX
def test_only_tracked_files_reach_the_graphify(home, tmp_path):
    root = tmp_path / "projeto"
    sha = repository(root, {"app.py": "def main(): ...\n"})
    made = study.build_map(home, root, sha, PROJECT_ID)
    assert made.graph is not None and "solto.py" not in made.graph.read_text()


@MACOS_SANDBOX
def test_a_ready_map_is_not_made_again_and_is_found(home, tmp_path):
    root = tmp_path / "projeto"
    sha = repository(root, {"app.py": "def main(): ...\n"})
    made = study.build_map(home, root, sha, PROJECT_ID)
    assert study.build_map(home, root, sha, PROJECT_ID) == made and len(calls(home)) == 2
    assert study.find_map(home, PROJECT_ID, sha) == made == study.find_map(home, PROJECT_ID, None)
    assert study.find_map(home, "p-outro", None) is None and study.find_map(home, "../x", None) is None


@MACOS_SANDBOX
def test_a_project_without_code_it_can_read_gets_an_empty_map(home, tmp_path):
    root = tmp_path / "projeto"
    sha = repository(root, {"README.md": "# só texto\n", "main.cbl": "IDENTIFICATION DIVISION.\n"})
    made = study.build_map(home, root, sha, PROJECT_ID)
    assert (made.code_files, made.graph, made.report) == (0, None, None)
    assert study.find_map(home, PROJECT_ID, None) == made


@MACOS_SANDBOX
def test_a_failure_leaves_no_finished_map(home, tmp_path, monkeypatch):
    root = tmp_path / "projeto"
    sha = repository(root, {"app.py": "def main(): ...\n"})
    monkeypatch.setattr(tools, "graphify_env", lambda home: {**_env(home), "FALHA": "extract"})
    monkeypatch.setattr(study, "graphify_env", tools.graphify_env)
    with pytest.raises(PermanentError, match="extract"):
        study.build_map(home, root, sha, PROJECT_ID)
    assert study.find_map(home, PROJECT_ID, None) is None
    assert sorted(path.name for path in (home / "setup").iterdir()) == ["graphify-home"]


def test_without_the_graphify_it_says_how_to_fix(home, tmp_path):
    root = tmp_path / "projeto"
    sha = repository(root, {"app.py": "x = 1\n"})
    tools.graphify_path(home).unlink()
    with pytest.raises(TransientError, match="Consertar"):
        study.build_map(home, root, sha, PROJECT_ID)
    with pytest.raises(PermanentError):
        study.build_map(home, root, "HEAD", PROJECT_ID)


def _env(home: Path) -> dict[str, str]:
    folder = home / "setup" / "graphify-home"
    return {"HOME": str(folder), "PATH": "/usr/bin:/bin", "LC_ALL": "en_US.UTF-8", "TMPDIR": str(folder)}


# --------------------------------------------------------------------------- Graphify de verdade


@pytest.mark.skipif(not REAL, reason="FACTORY_TEST_GRAPHIFY não indica o graphifyy 0.9.127")
def test_the_real_graphify_maps_offline_and_the_read_commands_work(tmp_path):
    home = tmp_path / "factory"
    (home / "tools" / "graphify").mkdir(parents=True)
    (home / "tools" / "graphify" / tools.GRAPHIFY_VERSION).symlink_to(Path(str(REAL)))
    assert tools.graphify_ready(home)
    root = tmp_path / "projeto"
    files = {
        "go.mod": "module example.test/app\n",
        "cmd/app/main.go": 'package main\n\nimport "example.test/app/store"\n\nfunc main() { store.New().Put("a") }\n',
        "store/store.go": "package store\n\ntype Memory struct{}\n\nfunc New() *Memory { return &Memory{} }\n\n"
        "func (m *Memory) Put(key string) {}\n",
        "README.md": "# app\n",
    }
    sha = repository(root, files)
    before = picture(root)
    made = study.build_map(home, root, sha, PROJECT_ID)
    assert picture(root) == before
    assert made.graph is not None and made.report is not None and made.code_files >= 2
    assert "Graph Report" in made.report.read_text()
    outline = subprocess.run(
        [str(made.program), "outline", "store/store.go", "--graph", str(made.graph)],
        capture_output=True, text=True, env=tools.graphify_env(home), cwd=tmp_path, timeout=120, check=False,
    )  # fmt: skip
    assert outline.returncode == 0 and "Put" in outline.stdout, outline.stdout + outline.stderr
    empty = repository(tmp_path / "vazio", {"README.md": "# só texto\n"})
    assert study.build_map(home, tmp_path / "vazio", empty, "p-vazio000000").code_files == 0
