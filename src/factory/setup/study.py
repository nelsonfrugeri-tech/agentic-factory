"""O mapa do modo Study: Graphify sobre os arquivos rastreados de um commit, fora do projeto e sem rede.

O código sai do repositório por `git archive` para uma pasta temporária da factory. O Graphify roda com a rede negada
pelo sandbox do macOS, sem chave de modelo no ambiente e sem nomear comunidades com LLM. Só a pasta do mapa recebe
escrita. O mapa é índice para achar código, nunca evidência: a citação continua sendo arquivo e linha.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError, ProjectMap, TransientError
from factory.setup.commands import run
from factory.setup.files import REINSTALL, private_dir
from factory.setup.project import git
from factory.setup.tools import GRAPHIFY_VERSION, graphify_env, graphify_path, graphify_ready

MAPS: Final = "maps"
DONE: Final = "done.json"
GRAPH: Final = "graph.json"
REPORT: Final = "GRAPH_REPORT.md"
GRAPHIFY_TIMEOUT_S: Final = 300
SANDBOX: Final = "/usr/bin/sandbox-exec"
_PROJECT: Final = re.compile(r"p-[0-9a-z]+")
_SHA: Final = re.compile(r"[0-9a-f]{40}")
_NO_CODE: Final = re.compile(r"found 0 code\b")


def map_folder(home: Path, project_id: str, base_sha: str) -> Path:
    if not _PROJECT.fullmatch(project_id) or not _SHA.fullmatch(base_sha):
        raise PermanentError("o mapa exige o projeto p-… e o SHA completo do commit")
    return home / MAPS / project_id / base_sha[:12]


def find_map(home: Path, project_id: str, base_sha: str | None) -> ProjectMap | None:
    """O mapa terminado: só conta a pasta com done.json, que é a última coisa gravada."""
    if base_sha is not None:
        return _read(home, map_folder(home, project_id, base_sha))
    if not _PROJECT.fullmatch(project_id):
        return None
    done = sorted((home / MAPS / project_id).glob(f"*/{DONE}"), key=lambda path: path.stat().st_mtime, reverse=True)
    return next((found for path in done if (found := _read(home, path.parent)) is not None), None)


def build_map(home: Path, repo: Path, base_sha: str, project_id: str) -> ProjectMap:
    folder = map_folder(home, project_id, base_sha)
    if (found := _read(home, folder)) is not None:
        return found
    if not graphify_ready(home):
        raise TransientError(f"falta o Graphify da factory, que faz o mapa do projeto. {REINSTALL}")
    for path in (home / MAPS, folder.parent, home / "setup", home / "setup" / "graphify-home"):
        private_dir(path)
    if folder.exists():  # sobra de uma tentativa que caiu antes do done.json
        shutil.rmtree(folder)
    with tempfile.TemporaryDirectory(dir=home / "setup", prefix="map-") as name:
        code_files = _graphify(home, repo, base_sha, Path(name), folder)
    marker = {"base_sha": base_sha, "graphify": GRAPHIFY_VERSION, "code_files": code_files}
    (folder / DONE).write_text(json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8")
    found = _read(home, folder)
    if found is None:
        raise PermanentError("o mapa foi gravado, mas não consegui lê-lo de volta")
    return found


def _graphify(home: Path, repo: Path, base_sha: str, work: Path, folder: Path) -> int:
    """Grava o mapa em `folder` e devolve quantos arquivos ele leu como código. Zero: não há o que mapear."""
    source, out = work / "src", work / "out"
    _export(repo, base_sha, source)
    profile = work / "graphify.sb"
    profile.write_text(_profile(work, home / "setup" / "graphify-home"), encoding="utf-8")
    sandboxed = [SANDBOX, "-f", str(profile), str(graphify_path(home))]
    extract = run([*sandboxed, "extract", str(source), "--code-only", "--out", str(out)], GRAPHIFY_TIMEOUT_S,
                  graphify_env(home), work)  # fmt: skip
    if not extract.ok and _NO_CODE.search(extract.text):
        folder.mkdir()  # linguagem que o Graphify não lê, ou só documentos: a leitura é direta
        return 0
    cluster = run([*sandboxed, "cluster-only", str(out), "--no-viz", "--no-label"], GRAPHIFY_TIMEOUT_S,
                  graphify_env(home), work)  # fmt: skip
    for step, done in (("extract", extract), ("cluster-only", cluster)):
        if not done.ok:
            raise PermanentError(f"o Graphify falhou em `{step}`: {done.error}. O projeto não mudou.")
    made = out / "graphify-out"
    manifest = _json(made / "manifest.json")
    if not (made / GRAPH).is_file() or not (made / REPORT).is_file() or not isinstance(manifest, dict):
        raise PermanentError("o Graphify terminou sem o mapa. O projeto não mudou.")
    shutil.rmtree(made / "cache", ignore_errors=True)  # cópia do código; o mapa não precisa dela
    made.rename(folder)
    return len(manifest)


def _export(repo: Path, base_sha: str, target: Path) -> None:
    """Só o que o commit rastreia. O filtro `data` recusa caminho absoluto, `..` e link para fora da pasta."""
    archived = git(repo, "archive", "--format=tar", base_sha)
    if not archived.ok:
        raise PermanentError(f"não consegui ler o commit {base_sha[:12]} do projeto")
    target.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archived.out), mode="r:") as tar:
        tar.extractall(target, filter="data")


def _profile(work: Path, graphify_home: Path) -> str:
    """Rede negada; escrita só na pasta deste mapa e na casa do Graphify."""
    allowed = " ".join(f'(subpath "{path.resolve()}")' for path in (work, graphify_home))
    devices = '(literal "/dev/null") (literal "/dev/tty") (literal "/dev/dtracehelper")'
    return (
        f"(version 1)\n(allow default)\n(deny network*)\n(deny file-write*)\n(allow file-write* {allowed} {devices})\n"
    )


def _read(home: Path, folder: Path) -> ProjectMap | None:
    marker = _json(folder / DONE)
    code_files = marker.get("code_files") if isinstance(marker, dict) else None
    version = marker.get("graphify") if isinstance(marker, dict) else None
    if not isinstance(code_files, int) or not isinstance(version, str):
        return None
    if code_files == 0:
        return ProjectMap(folder, None, None, version, 0, graphify_path(home))
    if not (folder / GRAPH).is_file() or not (folder / REPORT).is_file():
        return None
    return ProjectMap(folder, folder / GRAPH, folder / REPORT, version, code_files, graphify_path(home))


def _json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
