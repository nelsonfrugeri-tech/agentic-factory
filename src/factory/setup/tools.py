"""Ferramentas em versão fixa, dentro da pasta da factory."""

from __future__ import annotations

import io
import platform
import tarfile
import time
import urllib.request
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError, TransientError
from factory.setup.commands import run
from factory.setup.files import PRIVATE_DIR, private_dir, sha256, write
from factory.setup.program import uv_env, uv_path

GITLEAKS_VERSION: Final = "8.30.1"
GITLEAKS_URL: Final = f"https://github.com/gitleaks/gitleaks/releases/download/v{GITLEAKS_VERSION}/"
# Conferido em 2026-12-12 com gitleaks_8.30.1_checksums.txt, da mesma release.
GITLEAKS_SHA256: Final = {
    "arm64": (
        "gitleaks_8.30.1_darwin_arm64.tar.gz",
        "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
    ),
    "x86_64": ("gitleaks_8.30.1_darwin_x64.tar.gz", "dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709"),
}
SPECIFY_VERSION: Final = "1.4.9"
# As dependências do specify-cli ficam como estavam nesta data: a instalação dá o mesmo resultado sempre.
SPECIFY_AS_OF: Final = "2026-12-09T00:00:00Z"
GRAPHIFY_VERSION: Final = "0.9.127"
# Publicado em 2026-12-05. A data de corte guarda a regra de idade das fontes: tudo tem ao menos 7 dias em 2026-12-14.
GRAPHIFY_AS_OF: Final = "2026-12-07T00:00:00Z"
MAX_DOWNLOAD: Final = 60 * 1024 * 1024


def gitleaks_path(home: Path) -> Path:
    return home / "tools" / "gitleaks" / GITLEAKS_VERSION / "gitleaks"


def specify_path(home: Path) -> Path:
    return _specify_dir(home) / "bin" / "specify"


def specify_python(home: Path) -> Path:
    """Python com PyYAML, para SPECKIT_PYTHON_EXECUTABLE: os scripts do spec-kit leem o preset com ele."""
    return _specify_dir(home) / "env" / "specify-cli" / "bin" / "python"


def _specify_dir(home: Path) -> Path:
    return home / "tools" / "specify" / SPECIFY_VERSION


def graphify_path(home: Path) -> Path:
    return _graphify_dir(home) / "bin" / "graphify"


def _graphify_dir(home: Path) -> Path:
    return home / "tools" / "graphify" / GRAPHIFY_VERSION


def gitleaks_source() -> tuple[str, str]:
    """Endereço e SHA-256 para o processador deste Mac."""
    machine = platform.machine()
    if machine not in GITLEAKS_SHA256:
        raise PermanentError(f"Não há Gitleaks fixado para o processador {machine}.")
    name, digest = GITLEAKS_SHA256[machine]
    return GITLEAKS_URL + name, digest


def install_gitleaks(home: Path) -> str:
    """Baixa, confere e grava. Devolve o SHA-256 do executável."""
    url, digest = gitleaks_source()
    archive = fetch(url)
    if sha256(archive) != digest:
        raise PermanentError("O Gitleaks baixado não confere com o SHA-256 fixado. Parei antes de usá-lo.")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        member = tar.extractfile("gitleaks")
        if member is None:
            raise PermanentError("O pacote do Gitleaks não tem o executável esperado.")
        program = member.read()
    target = gitleaks_path(home)
    for folder in reversed(target.parents[:3]):
        private_dir(folder)
    write(target, program, PRIVATE_DIR)
    return sha256(program)


def fetch(url: str) -> bytes:
    """Três tentativas. Sem rede, a instalação para antes de tocar na configuração da pessoa."""
    for attempt in range(3):
        if attempt:
            time.sleep(attempt * 2)
        try:
            with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - endereço fixo, https
                data: bytes = response.read(MAX_DOWNLOAD + 1)
        except OSError:
            continue
        if len(data) > MAX_DOWNLOAD:
            raise PermanentError("O arquivo baixado é maior do que o esperado.")
        return data
    raise TransientError("Não consegui baixar o Gitleaks do GitHub. Veja a sua internet.")


def specify_ready(home: Path) -> bool:
    version = run([str(specify_path(home)), "--version"], timeout=30)
    yaml = run([str(specify_python(home)), "-c", "import yaml"], timeout=30)
    return version.ok and version.text.split()[-1:] == [SPECIFY_VERSION] and yaml.ok


def install_specify(home: Path) -> None:
    """Ambiente só da factory: não muda o `specify` que a pessoa já tenha."""
    _install_tool(home, _specify_dir(home), f"specify-cli=={SPECIFY_VERSION}", SPECIFY_AS_OF, ())
    if not specify_ready(home):
        raise TransientError(f"O specify-cli=={SPECIFY_VERSION} foi instalado, mas não respondeu. Veja a sua internet.")


def graphify_ready(home: Path) -> bool:
    done = run([str(graphify_path(home)), "--version"], timeout=60, env=graphify_env(home))
    return done.ok and done.text.split()[-1:] == [GRAPHIFY_VERSION]


def graphify_env(home: Path) -> dict[str, str]:
    """Só o básico, sem chave de API: sem chave, o Graphify não tem como chamar um modelo hospedado."""
    folder = home / "setup" / "graphify-home"
    return {"HOME": str(folder), "PATH": "/usr/bin:/bin", "LC_ALL": "en_US.UTF-8", "TMPDIR": str(folder)}


def install_graphify(home: Path) -> None:
    """O mapa do modo Study. Mesma regra do spec-kit: pasta própria, versão fixa e fontes com data de corte."""
    _install_tool(home, _graphify_dir(home), f"graphifyy=={GRAPHIFY_VERSION}", GRAPHIFY_AS_OF, ("--python", "3.14"))
    private_dir(home / "setup")
    private_dir(home / "setup" / "graphify-home")
    if not graphify_ready(home):
        raise TransientError(f"O graphifyy=={GRAPHIFY_VERSION} foi instalado, mas não respondeu. Veja a sua internet.")


def _install_tool(home: Path, folder: Path, package: str, as_of: str, extra: tuple[str, ...]) -> None:
    for path in (*reversed(folder.parents[:2]), folder):
        private_dir(path)
    env = {**uv_env(home), "UV_TOOL_DIR": str(folder / "env"), "UV_TOOL_BIN_DIR": str(folder / "bin")}
    argv = [str(uv_path(home)), "tool", "install", "--force", "--no-config", *extra, "--exclude-newer", as_of, package]
    result = run(argv, timeout=300, env=env)
    if not result.ok:
        raise TransientError(f"Não consegui instalar o {package}: {result.error}. Veja a sua internet.")
