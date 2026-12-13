"""M-01 e M-03: o `curl | sh`, com HOME temporário e programas falsos que só anotam a chamada."""

from __future__ import annotations

import hashlib
import io
import os
import pty
import re
import subprocess
import tarfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCRIPT = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
REPO = "https://github.com/nelsonfrugeri-tech/agentic-factory"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
UV_NAME = "uv-aarch64-apple-darwin"
LOG = '#!/bin/sh\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
UV = 'case "$*" in "tool dir --bin") echo "$TOOLS" ;; "tool install"*) exit "${UV_CODE:-0}" ;; esac\n'


@dataclass
class Mac:
    """`system` e `user` são o que `uname` e `id` respondem."""

    root: Path
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("home", "bin", "tools"):
            (self.root / name).mkdir()
        self.env = {
            "HOME": str(self.root / "home"),
            "PATH": f"{self.root / 'bin'}:/usr/bin:/bin",
            "CALLS": str(self.root / "calls"),
            "TOOLS": str(self.root / "tools"),
            "TMPDIR": str(self.root),
        }
        self.fake("uname", '[ "$1" = -m ] && echo arm64 || echo "${SYSTEM:-Darwin}"', log=False)
        self.fake("id", 'echo "${WHO:-501}"', log=False)
        self.fake("git", 'exit "${GIT_CODE:-0}"')
        self.fake("uv", UV)
        self.fake("curl", "exit 9")
        self.fake("factory", "exit 0", folder="tools")

    def fake(self, name: str, body: str, *, log: bool = True, folder: str = "bin") -> None:
        path = self.root / folder / name
        path.write_text((LOG if log else "#!/bin/sh\n") + body + "\n")
        path.chmod(0o755)

    def run(self, *args: str, script: str = SCRIPT, **env: str) -> subprocess.CompletedProcess[str]:
        """Como no `curl | sh`: o script chega pela entrada, e não há terminal."""
        return subprocess.run(
            ["/bin/sh", "-s", "--", *args],
            input=script,
            env=self.env | env,
            cwd=self.root / "home",
            capture_output=True,
            text=True,
            timeout=60,
            start_new_session=True,
        )

    @property
    def calls(self) -> list[str]:
        path = Path(self.env["CALLS"])
        return path.read_text().splitlines() if path.exists() else []

    def untouched(self) -> bool:
        asked = all(call.startswith("git ls-remote") for call in self.calls)
        return asked and not any((self.root / "home").iterdir())


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def test_installs_the_pinned_version_and_opens_the_installer(mac: Mac) -> None:
    done = mac.run("--yes")
    assert done.returncode == 0, done.stderr
    assert mac.calls == [
        f"git ls-remote --exit-code {REPO} refs/tags/v{VERSION} refs/heads/v{VERSION}",
        "uv tool install --force --reinstall --link-mode copy --no-config --python 3.14 "
        f"--exclude-newer 7 days git+{REPO}@v{VERSION}",
        "uv tool dir --bin",
        "uv tool update-shell",
        "factory install --yes",
    ]


def test_version_is_the_one_of_the_package() -> None:
    assert re.findall(r'^VERSION="(.+)"$', SCRIPT, re.MULTILINE) == [VERSION]


def test_uv_version_is_the_one_of_the_ci() -> None:
    (version,) = re.findall(r'^UV_VERSION="(.+)"$', SCRIPT, re.MULTILINE)
    assert f'version: "{version}"' in (ROOT / ".github" / "workflows" / "factory.yml").read_text(encoding="utf-8")


def test_another_branch_can_be_installed(mac: Mac) -> None:
    assert mac.run("--yes", "--ref", "feature/x").returncode == 0
    assert any(call.endswith(f"git+{REPO}@feature/x") for call in mac.calls)


def test_a_download_cut_anywhere_runs_nothing(mac: Mac) -> None:
    lines = SCRIPT.splitlines(keepends=True)
    assert lines[-1] == "}\n"
    for size in range(len(lines)):
        mac.run("--yes", script="".join(lines[:size]))
        assert mac.calls == [], f"cortado na linha {size}"
        assert mac.untouched()


@pytest.mark.parametrize(
    ("args", "env", "said"),
    [
        (["--yes"], {"SYSTEM": "Linux"}, "só funciona no macOS"),
        (["--yes"], {"WHO": "0"}, "sem sudo"),
        ([], {}, "rode em um terminal"),
        (["--yes", "--ref"], {}, "falta o valor"),
        (["--yes", "--ref", "-x"], {}, "--ref inválido"),
        (["--yes", "--ref", "a b"], {}, "--ref inválido"),
        (["--yes", "--ref", "a;id"], {}, "--ref inválido"),
        (["--outra"], {}, "opção desconhecida"),
        (["--yes"], {"GIT_CODE": "2"}, f"a versão v{VERSION} ainda não foi publicada"),
        (["--yes", "--ref", "nada"], {"GIT_CODE": "2"}, "não achei a tag nem a branch nada"),
        (["--yes"], {"GIT_CODE": "128"}, "não consegui falar com o GitHub"),
    ],
)
def test_what_cannot_go_on_is_explained_and_changes_nothing(
    mac: Mac, args: list[str], env: dict[str, str], said: str
) -> None:
    done = mac.run(*args, **env)
    assert done.returncode == 1
    assert said in done.stderr
    assert mac.untouched()


def test_a_failed_install_does_not_open_the_installer(mac: Mac) -> None:
    done = mac.run("--yes", UV_CODE="2")
    assert done.returncode == 1
    assert "o uv não instalou a factory" in done.stderr
    assert not any(call.startswith("factory") for call in mac.calls)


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
    mac.fake("curl", f'while [ "$1" != -o ]; do shift; done; cp "{package}" "$2"')
    digest = hashlib.sha256(buffer.getvalue()).hexdigest()
    return re.sub(rf"(name={UV_NAME}; sum=)[0-9a-f]{{64}}", rf"\g<1>{digest}", SCRIPT)


def test_missing_uv_is_installed_after_saying_so(mac: Mac) -> None:
    done = mac.run("--yes", script=without_uv(mac))
    assert done.returncode == 0, done.stderr
    assert "Falta o uv. Vou instalar" in done.stdout
    assert sorted(path.name for path in (mac.root / "home" / ".local" / "bin").iterdir()) == ["uv", "uvx"]
    assert mac.calls[-1] == "factory install --yes"
    assert not list(mac.root.glob("tmp.*"))  # a pasta do download sai


def test_uv_with_another_hash_is_refused(mac: Mac) -> None:
    without_uv(mac)
    done = mac.run("--yes")  # o script oficial, com o hash oficial
    assert done.returncode == 1
    assert "o uv baixado não confere" in done.stderr
    assert not any((mac.root / "home").iterdir())
    assert not any(call.startswith(("uv ", "factory")) for call in mac.calls)


@pytest.mark.parametrize(("answer", "code"), [("n", 1), ("s", 0)])
def test_the_person_is_asked_before_uv_is_installed(mac: Mac, answer: str, code: int) -> None:
    """Com terminal de verdade: a resposta vem dele, e não da entrada, que é o script."""
    path = mac.root / "install.sh"
    path.write_text(without_uv(mac))
    child, terminal = pty.fork()
    if child == 0:
        os.execve("/bin/sh", ["sh", "-c", f'cat "{path}" | sh'], mac.env)  # noqa: S606 - é o que a pessoa digita
    seen = b""
    while b"[s/N]" not in seen:
        seen += os.read(terminal, 1024)
    os.write(terminal, f"{answer}\n".encode())
    while True:
        try:
            more = os.read(terminal, 1024)
        except OSError:  # no Linux, o fim do terminal é um erro
            break
        if not more:
            break
        seen += more
    _, status = os.waitpid(child, 0)
    os.close(terminal)
    assert os.waitstatus_to_exitcode(status) == code, seen.decode()
    assert (mac.calls[-1] == "factory install") == (code == 0)
    if code:
        assert mac.untouched()
