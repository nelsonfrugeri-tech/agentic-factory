"""M-01, M-03 e M-10: o `curl | sh`, em um terminal de verdade, com HOME temporário e programas falsos."""

from __future__ import annotations

import hashlib
import io
import os
import re
import signal
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.terminal import CTRL_C, CTRL_D, talk

ROOT = Path(__file__).parents[2]
RAW = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
REF = "0123456789abcdef0123456789abcdef01234567"
SCRIPT = RAW.replace("@REF@", REF)
SOURCE = f"git+https://github.com/nelsonfrugeri-tech/agentic-factory@{REF}"
UV_NAME = "uv-aarch64-apple-darwin"
LOG = '#!/bin/sh\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
# O instalador só pode abrir com a entrada no terminal, a origem informada e o cache dentro da pasta temporária.
UV = """case "$*" in
  *"factory --help") exit "${HELP_CODE:-0}" ;;
  *"factory install")
    [ -t 0 ] && echo "terminal $FACTORY_SOURCE" >> "$CALLS"
    case "$UV_CACHE_DIR $UV_PYTHON_CACHE_DIR $UV_PYTHON_INSTALL_DIR" in
      "$TMPDIR"/*/cache\\ "$TMPDIR"/*/archives\\ "$TMPDIR"/*/python) ;;
      *) echo "fora da pasta temporária" >> "$CALLS" ;;
    esac
    mkdir -p "$UV_CACHE_DIR"; exit "${INSTALL_CODE:-0}" ;;
esac
"""
RUN = "uv tool run --isolated --no-config --managed-python --python 3.14 --exclude-newer 7 days"
OPENED = [f"{RUN} --from {SOURCE} factory --help", f"{RUN} --from {SOURCE} factory install", f"terminal {SOURCE}"]


@dataclass
class Mac:
    """`system` e `user` são o que `uname` e `id` respondem."""

    root: Path
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("home", "bin", "tmp"):
            (self.root / name).mkdir()
        self.env = {
            "HOME": str(self.root / "home"),
            "PATH": f"{self.root / 'bin'}:/usr/bin:/bin",
            "CALLS": str(self.root / "calls"),
            "TMPDIR": str(self.root / "tmp"),
        }
        self.fake("uname", '[ "$1" = -m ] && echo arm64 || echo "${SYSTEM:-Darwin}"', log=False)
        self.fake("id", 'echo "${WHO:-501}"', log=False)
        self.fake("git", "exit 0", log=False)
        self.fake("uv", UV)
        self.fake("curl", "exit 9")

    def fake(self, name: str, body: str, *, log: bool = True) -> None:
        path = self.root / "bin" / name
        path.write_text((LOG if log else "#!/bin/sh\n") + body + "\n")
        path.chmod(0o755)

    def run(self, *answers: tuple[str, str], script: str = SCRIPT, args: str = "", **env: str) -> tuple[int, str]:
        """Como a pessoa digita: o script chega pela entrada, e o terminal é outro."""
        path = self.root / "install.sh"
        path.write_text(script)
        command = f'cat "{path}" | sh {args}'
        return talk(lambda: os.execve("/bin/sh", ["sh", "-c", command], self.env | env), answers)  # noqa: S606

    @property
    def calls(self) -> list[str]:
        path = Path(self.env["CALLS"])
        return path.read_text().splitlines() if path.exists() else []

    def untouched(self) -> bool:
        return self.calls == [] and not any((self.root / "home").iterdir()) and not any((self.root / "tmp").iterdir())


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def test_opens_the_installer_of_the_pinned_commit_in_a_temporary_folder(mac: Mac) -> None:
    code, seen = mac.run()
    assert code == 0, seen
    assert mac.calls == OPENED
    assert "Nada é instalado antes da sua confirmação" in seen
    assert not any((mac.root / "tmp").iterdir()) and not any((mac.root / "home").iterdir())


def test_uv_version_is_the_one_of_the_ci() -> None:
    (version,) = re.findall(r'^UV_VERSION="(.+)"$', RAW, re.MULTILINE)
    assert f'version: "{version}"' in (ROOT / ".github" / "workflows" / "factory.yml").read_text(encoding="utf-8")


def test_a_download_cut_anywhere_runs_nothing(mac: Mac) -> None:
    lines = SCRIPT.splitlines(keepends=True)
    assert lines[-1] == "}\n"
    for size in range(len(lines)):
        mac.run(script="".join(lines[:size]))
        assert mac.untouched(), f"cortado na linha {size}"


@pytest.mark.parametrize(
    ("script", "args", "env", "said"),
    [
        (RAW, "", {}, "use o endereço publicado"),
        (SCRIPT.replace(REF, ""), "", {}, "use o endereço publicado"),
        (SCRIPT.replace(REF, "main"), "", {}, "use o endereço publicado"),
        (SCRIPT, "-s -- --yes", {}, "não tem opções"),
        (SCRIPT, "", {"SYSTEM": "Linux"}, "só funciona no macOS"),
        (SCRIPT, "", {"WHO": "0"}, "sem sudo"),
    ],
)
def test_what_cannot_go_on_is_explained_and_changes_nothing(
    mac: Mac, script: str, args: str, env: dict[str, str], said: str
) -> None:
    code, seen = mac.run(script=script, args=args, **env)
    assert code == 1
    assert said in seen and "Nada foi mudado" in seen
    assert mac.untouched()


def test_without_a_terminal_nothing_runs(mac: Mac) -> None:
    done = subprocess.run(
        ["/bin/sh"], input=SCRIPT, env=mac.env, capture_output=True, text=True, timeout=60, start_new_session=True
    )
    assert done.returncode == 1
    assert "rode em um terminal" in done.stderr
    assert mac.untouched()


def test_an_installer_that_does_not_open_is_explained(mac: Mac) -> None:
    code, seen = mac.run(HELP_CODE="2")
    assert code == 1
    assert "não abri o instalador" in seen
    assert mac.calls == OPENED[:1]


def test_the_end_of_the_installer_is_the_end_of_the_command(mac: Mac) -> None:
    assert mac.run(INSTALL_CODE="1")[0] == 1
    assert not any((mac.root / "tmp").iterdir())


# --------------------------------------------------------------------------- sem uv


def without_uv(mac: Mac) -> str:
    """Tira o uv e serve um pacote falso pelo curl. Devolve o script com o hash desse pacote."""
    (mac.root / "bin" / "uv").unlink()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name in ("uv", "uvx"):
            data = (LOG + UV).encode()
            info = tarfile.TarInfo(f"{UV_NAME}/{name}")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    package = mac.root / "uv-falso.tar.gz"
    package.write_bytes(buffer.getvalue())
    mac.fake("curl", f'while [ "$1" != -o ]; do shift; done; cp "{package}" "$2"', log=False)
    digest = hashlib.sha256(buffer.getvalue()).hexdigest()
    return re.sub(rf"(name={UV_NAME}; sum=)[0-9a-f]{{64}}", rf"\g<1>{digest}", SCRIPT)


def test_missing_uv_is_installed_after_the_person_accepts(mac: Mac) -> None:
    code, seen = mac.run(("[s/N] ", "s\r"), script=without_uv(mac))
    assert code == 0, seen
    assert seen.index("Falta o uv") < seen.index("[s/N]")
    assert sorted(path.name for path in (mac.root / "home" / ".local" / "bin").iterdir()) == ["uv", "uvx"]
    assert mac.calls == ["uv tool update-shell", *OPENED]
    assert not any((mac.root / "tmp").iterdir())


@pytest.mark.parametrize("answer", ["n\r", "\r", CTRL_C, CTRL_D])
def test_uv_is_not_installed_without_a_yes(mac: Mac, answer: str) -> None:
    code, _ = mac.run(("[s/N] ", answer), script=without_uv(mac))
    assert code in ((130, -signal.SIGINT) if answer == CTRL_C else (1,))  # o sh do Linux termina pelo próprio sinal
    assert mac.untouched()


def test_uv_with_another_hash_is_refused(mac: Mac) -> None:
    without_uv(mac)
    code, seen = mac.run(("[s/N] ", "s\r"))  # o script oficial, com o hash oficial
    assert code == 1
    assert "o uv baixado não confere" in seen
    assert mac.untouched()
