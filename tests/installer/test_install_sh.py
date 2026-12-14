"""B-32, B-33 e M-10: o `curl | sh`, em um terminal de verdade, com HOME temporária e programas falsos."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import signal
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from factory.contracts import INSTALL_COMMAND
from tests.terminal import CTRL_C, talk

ROOT = Path(__file__).parents[2]
RAW = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
REF = "0123456789abcdef0123456789abcdef01234567"
SOURCE = f"git+https://github.com/nelsonfrugeri-tech/agentic-factory@{REF}"
NAMES = {"arm64": "uv-aarch64-apple-darwin", "x86_64": "uv-x86_64-apple-darwin"}
LOG = '#!/bin/sh\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
# O uv baixado só trabalha dentro da pasta temporária e a partir de uma pasta que existe. A tela precisa do terminal.
UV = """case "$UV_CACHE_DIR $UV_PYTHON_CACHE_DIR $UV_PYTHON_INSTALL_DIR $UV_TOOL_DIR $0" in
  "$TMPDIR"/*/cache\\ "$TMPDIR"/*/archives\\ "$TMPDIR"/*/python\\ "$TMPDIR"/*/tools\\ "$TMPDIR"/*/uv) ;;
  *) echo "fora da pasta temporária" >> "$CALLS" ;;
esac
pwd -P >/dev/null || echo "pasta que não existe" >> "$CALLS"
case "$*" in
  *"factory --help") echo "Baixando o Python" >&2; mkdir -p "$UV_CACHE_DIR"; exit "${HELP_CODE:-0}" ;;
  *"factory setup")
    [ -t 0 ] && [ "$0" = "$FACTORY_UV" ] && [ -x "$0" ] && echo "tela: $FACTORY_SYSTEM; $FACTORY_SOURCE" >> "$CALLS"
    exit "${SETUP_CODE:-0}" ;;
esac
"""
RUN = "uv tool run --isolated --no-config --managed-python --python 3.14 --exclude-newer 7 days"
OPENED = [
    f"{RUN} --from {SOURCE} factory --help",
    f"{RUN} --from {SOURCE} factory setup",
    f"tela: macOS, Apple Silicon; {SOURCE}",
]
# Baixa o pacote ou só responde se alcançou o site. CURL_CODE e SITE_CODE são o que ele devolve em cada caso.
CURL = """case "$*" in *"--progress-bar"*) echo "#### 100%" >&2; [ -z "${CURL_CODE:-}" ] || exit "$CURL_CODE" ;;
  *) exit "${SITE_CODE:-0}" ;; esac
for url; do :; done
while [ "$1" != -o ]; do shift; done
cp "$PACKAGE" "$2"; echo "$url" >> "$CALLS.urls"
"""


@dataclass
class Mac:
    """`SYSTEM`, `MACHINE` e `WHO` são o que `uname` e `id` respondem."""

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
            "PACKAGE": str(self.package()),
        }
        self.fake("uname", '[ "$1" = -m ] && echo "${MACHINE:-arm64}" || echo "${SYSTEM:-Darwin}"')
        self.fake("id", 'echo "${WHO:-501}"')
        self.fake("git", "exit 0")
        self.fake("curl", CURL)
        digest = hashlib.sha256(Path(self.env["PACKAGE"]).read_bytes()).hexdigest()
        self.script = re.sub(r"\bsum=[0-9a-f]{64}", f"sum={digest}", RAW.replace("@REF@", REF))

    def package(self) -> Path:
        """O uv de mentira, com a pasta dos dois processadores."""
        path = self.root / "uv-falso.tar.gz"
        with tarfile.open(path, mode="w:gz") as tar:
            for name in (f"{folder}/{program}" for folder in NAMES.values() for program in ("uv", "uvx")):
                data = (LOG + UV).encode()
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                tar.addfile(info, io.BytesIO(data))
        return path

    def fake(self, name: str, body: str, *, log: bool = False) -> None:
        path = self.root / "bin" / name
        path.write_text((LOG if log else "#!/bin/sh\n") + body + "\n")
        path.chmod(0o755)

    def run(
        self, *answers: tuple[str, str], script: str | None = None, args: str = "", before: str = "", **env: str
    ) -> tuple[int, str]:
        """Como a pessoa digita: o script chega pela entrada, e o terminal é outro."""
        path = self.root / "install.sh"
        path.write_text(self.script if script is None else script)
        command = f'{before}cat "{path}" | sh {args}'
        return talk(lambda: os.execve("/bin/sh", ["sh", "-c", command], self.env | env), answers)  # noqa: S606

    @property
    def calls(self) -> list[str]:
        path = Path(self.env["CALLS"])
        return path.read_text().splitlines() if path.exists() else []

    def clean(self) -> bool:
        return not any((self.root / "home").iterdir()) and not any((self.root / "tmp").iterdir())


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def test_one_command_downloads_with_progress_and_opens_the_screen(mac: Mac) -> None:
    code, seen = mac.run()
    assert code == 0, seen
    assert mac.calls == OPENED
    steps = ["Preparando a sua factory", "Nada é instalado antes do seu sim", "#### 100%", "Baixando o Python"]
    assert [seen.index(text) for text in steps] == sorted(seen.index(text) for text in steps)
    assert "[s/N]" not in seen  # nenhuma pergunta antes da tela
    assert mac.clean()


@pytest.mark.parametrize(("machine", "system"), [("arm64", "macOS, Apple Silicon"), ("x86_64", "macOS, Intel")])
def test_the_processor_chooses_the_download_and_its_hash(mac: Mac, machine: str, system: str) -> None:
    assert mac.run(MACHINE=machine)[0] == 0
    assert mac.calls[-1] == f"tela: {system}; {SOURCE}"
    (url,) = Path(f"{mac.env['CALLS']}.urls").read_text().splitlines()
    assert url.endswith(f"/{NAMES[machine]}.tar.gz")
    assert len(set(re.findall(r"\bsum=([0-9a-f]{64})", RAW))) == 2


def test_a_folder_that_was_deleted_is_not_a_problem(mac: Mac) -> None:
    """O caso real: o terminal aberto em uma pasta apagada. O uv recusaria, e a mensagem culparia a internet."""
    gone = mac.root / "apagada"
    gone.mkdir()
    code, seen = mac.run(before=f'cd "{gone}" && rmdir "{gone}" && ')
    assert code == 0, seen
    assert not gone.exists() and mac.calls == OPENED


def test_the_uv_of_the_person_is_never_called(mac: Mac) -> None:
    mac.fake("uv", 'echo "uv da pessoa" >> "$CALLS"; exit 1')
    theirs = (mac.root / "bin" / "uv").read_bytes()
    assert mac.run()[0] == 0
    assert mac.calls == OPENED
    assert (mac.root / "bin" / "uv").read_bytes() == theirs


def test_uv_version_is_the_one_of_the_ci() -> None:
    (version,) = re.findall(r'^UV_VERSION="(.+)"$', RAW, re.MULTILINE)
    assert f'version: "{version}"' in (ROOT / ".github" / "workflows" / "factory.yml").read_text(encoding="utf-8")


def test_the_command_shown_is_the_official_one() -> None:
    assert f'AGAIN="{INSTALL_COMMAND}"' in RAW


def test_a_download_cut_anywhere_runs_nothing(mac: Mac) -> None:
    lines = mac.script.splitlines(keepends=True)
    assert lines[-1] == "}\n"
    for size in range(len(lines)):
        mac.run(script="".join(lines[:size]))
        assert mac.clean() and mac.calls == [], f"cortado na linha {size}"


# --------------------------------------------------------------------------- quando não dá


def test_another_system_gets_a_kind_explanation_and_no_command(mac: Mac) -> None:
    for system, machine, said in (
        ("Linux", "x86_64", "só mora no Mac"),
        ("MINGW64_NT", "x86_64", "só mora no Mac"),
        ("Darwin", "ppc", "não conheço o processador"),
    ):
        code, seen = mac.run(SYSTEM=system, MACHINE=machine)
        assert code == 1
        assert said in seen and "Nada foi instalado" in seen and "curl" not in seen
        assert mac.clean() and mac.calls == []


@pytest.mark.parametrize(
    ("ref", "args", "env", "said"),
    [
        ("@REF@", "", {}, "rascunho do instalador"),
        ("", "", {}, "rascunho do instalador"),
        ("main", "", {}, "rascunho do instalador"),
        (REF, "-s -- --yes", {}, "não tem opções"),
        (REF, "", {"WHO": "0"}, "sem sudo"),
        (REF, "", {"CURL_CODE": "6"}, "Parece ser a sua internet"),
        (REF, "", {"CURL_CODE": "22"}, "a resposta foi um erro"),
        (REF, "", {"CURL_CODE": "23"}, "espaço no disco"),
        (REF, "", {"CURL_CODE": "60"}, "VPN e rede de empresa"),
        (REF, "", {"HELP_CODE": "2", "SITE_CODE": "6"}, "Parece ser a sua internet"),
        (REF, "", {"HELP_CODE": "2", "SITE_CODE": "60"}, "VPN e rede de empresa"),
        (REF, "", {"HELP_CODE": "2"}, "a sua internet parece boa"),
    ],
)
def test_each_failure_says_its_cause_and_the_next_step(
    mac: Mac, ref: str, args: str, env: dict[str, str], said: str
) -> None:
    code, seen = mac.run(script=mac.script.replace(REF, ref), args=args, **env)
    assert code == 1
    assert said in seen and "Nada foi instalado" in seen and INSTALL_COMMAND in seen
    assert not any(call.startswith("tela") for call in mac.calls)
    assert mac.clean()


def test_a_full_disk_is_not_blamed_on_the_internet(mac: Mac) -> None:
    mac.fake("df", 'printf "Filesystem 1024-blocks Used Available\\n/dev/x 100 99 1000 99%% /\\n"')
    code, seen = mac.run(HELP_CODE="2", SITE_CODE="6")
    assert code == 1 and "Falta espaço no disco" in seen and "internet" not in seen


def test_a_mac_without_git_gets_the_command_to_install_it(mac: Mac) -> None:
    """O git do Mac é um atalho até a pessoa instalar as ferramentas da Apple."""
    (mac.root / "bin" / "git").unlink()
    if shutil.which("git", path="/usr/bin:/bin") not in (None, "/usr/bin/git"):
        pytest.skip("o git deste sistema fica em outro lugar")
    mac.fake("xcode-select", "exit 2")
    code, seen = mac.run()
    assert code == 1
    assert "Falta o git" in seen
    assert seen.index("xcode-select --install") < seen.index(INSTALL_COMMAND)
    assert mac.clean() and mac.calls == []


def test_a_package_with_another_hash_is_refused(mac: Mac) -> None:
    code, seen = mac.run(script=RAW.replace("@REF@", REF))  # o script oficial, com o hash oficial
    assert code == 1
    assert "não é o original" in seen and INSTALL_COMMAND in seen
    assert mac.clean() and mac.calls == []


def test_without_a_terminal_nothing_runs(mac: Mac) -> None:
    done = subprocess.run(
        ["/bin/sh"], input=mac.script, env=mac.env, capture_output=True, text=True, timeout=60, start_new_session=True
    )
    assert done.returncode == 1
    assert "Abra o Terminal" in done.stderr and INSTALL_COMMAND in done.stderr
    assert mac.clean() and mac.calls == []


def test_giving_up_while_it_downloads_leaves_nothing(mac: Mac) -> None:
    mac.fake("curl", "echo baixando >&2; sleep 30")
    code, seen = mac.run(("baixando", CTRL_C))
    assert code in (130, -signal.SIGINT)
    assert "Nada foi instalado" in seen
    assert mac.clean() and mac.calls == []


def test_the_end_of_the_screen_is_the_end_of_the_command(mac: Mac) -> None:
    code, seen = mac.run(SETUP_CODE="1")
    assert code == 1 and "Nada foi instalado" not in seen  # quem diz o que mudou é a tela
    assert mac.clean()
