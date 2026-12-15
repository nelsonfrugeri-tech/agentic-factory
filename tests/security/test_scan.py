"""Scanners: o que a branch do run escreve não muda o que é analisado, e falha nunca parece resultado limpo."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

import pytest
import security_samples as samples
from security_project import BANDIT, FakeScanner, PlainRedactor, Project, secret_finding

from factory.contracts import Finding, Severity, ShaPair
from factory.security.scan import ScanResult, load, save, scan
from factory.security.secrets import Secrets

GRAVE = "import subprocess\n\n\ndef run(name):\n    return subprocess.call('ls ' + name, shell=True)\n"
GITLEAKS = os.environ.get("FACTORY_TEST_GITLEAKS")


def run(project: Project, bandit: Sequence[str] = BANDIT, scanner: FakeScanner | None = None) -> ScanResult:
    secrets = Secrets(PlainRedactor())
    return scan(project.repo, project.shas, project.changed, bandit, scanner or FakeScanner(), secrets)


def blocking(result: ScanResult) -> list[tuple[str, int | None]]:
    return [(f.location, f.line) for f in result.findings if f.severity is Severity.BLOCKING]


def test_clean_change_has_no_finding_and_no_failure(project: Project) -> None:
    result = run(project)
    assert result.findings == () and result.failures == ()


def test_planted_fault_is_grave(project: Project) -> None:
    project.change({"app/run.py": GRAVE})
    assert blocking(run(project)) == [("app/run.py", 5)]


def test_nosec_does_not_hide_and_leaves_a_sign(project: Project) -> None:
    project.change({"app/run.py": GRAVE.replace("shell=True)", "shell=True)  # nosec")})
    result = run(project)
    assert blocking(result) == [("app/run.py", 5)]
    assert "ignorar esta linha" in result.findings[0].body
    assert any("app/run.py" in note and "não obedece" in note for note in result.notes)
    assert not any("PR" in note for note in result.notes)


def test_project_configuration_does_not_hide(project: Project) -> None:
    project.change(
        {
            "app/run.py": GRAVE,
            ".bandit": "[bandit]\nskips = B602\nexclude = /app\n",
            "pyproject.toml": '[tool.bandit]\nskips = ["B602"]\nexclude_dirs = ["app"]\n',
            ".gitattributes": "*.py binary -diff\n",
        }
    )
    result = run(project)
    assert blocking(result) == [("app/run.py", 5)]
    assert any(".bandit" in note for note in result.notes)
    assert not any("PR" in note for note in result.notes)


@pytest.mark.parametrize("path", [".tox/run.py", "build.egg/run.py", "a b/é,x.py", "-r.py", "tool"])
def test_path_does_not_hide(project: Project, path: str) -> None:
    project.git("config", "core.quotePath", "false")
    project.change({path: "#!/usr/bin/env python3\n" + GRAVE})
    assert blocking(run(project)) == [(path, 6)]


def test_only_changed_lines_are_grave(project: Project) -> None:
    project.base = project.commit({"app/run.py": GRAVE})
    project.change({"app/run.py": GRAVE + "\n\nX = 1\n"})
    result = run(project)
    assert result.findings == () and any("esta branch não mudou" in note for note in result.notes)


@pytest.mark.parametrize("bandit", [("/nao/existe",), ("false",), ("echo", "{}"), ("echo", "x")])
def test_broken_bandit_is_a_failure(project: Project, bandit: Sequence[str]) -> None:
    assert len(run(project, bandit).failures) == 1


def test_file_bandit_cannot_read_is_a_failure(project: Project) -> None:
    project.change({"app/old.py": "print 'x'\n"})
    assert "sem leitura possível" in run(project).failures[0]


def test_broken_secret_scanner_is_a_failure_and_keeps_the_rest(project: Project) -> None:
    project.change({"app/run.py": GRAVE})
    result = run(project, scanner=FakeScanner(broken=True))
    assert len(result.failures) == 1 and blocking(result)


def test_code_of_the_change_is_never_imported(project: Project) -> None:
    marker = project.root / "executed"
    evil = f"open({str(marker)!r}, 'w').write('x')\n"
    project.change({"json.py": evil, "bandit.py": evil, "sitecustomize.py": evil})
    assert run(project).failures == ()
    assert not marker.exists()


def test_hardcoded_secret_never_shows_its_value(project: Project) -> None:
    project.change({"app/conf.py": f'DB_PASSWORD = "{samples.PASSWORD}"\nKEY_ID = "{samples.AWS}"\n'})
    leak = secret_finding("app/conf.py", 2)
    noisy = Finding(leak.severity, None, leak.location, 2, "regra", f"achou {samples.AWS}", leak.fingerprint)
    result = run(project, scanner=FakeScanner([noisy]))
    text = repr(result)
    assert blocking(result) == [("app/conf.py", 2)]
    assert not any(secret in text for secret in samples.SECRETS)


def test_other_languages_are_declared_as_not_analysed(project: Project) -> None:
    project.change({"web/app.js": "eval(location.hash)\n"})
    assert any("web/app.js" in note for note in run(project).notes)


def test_saved_result_is_only_for_the_same_shas(project: Project, tmp_path: Path) -> None:
    project.change({"app/run.py": GRAVE})
    result, path = run(project), tmp_path / "scan.json"
    save(result, project.shas, path)
    assert load(path, project.shas) == result
    assert load(path, ShaPair(project.base, project.base)) is None


class Gitleaks:
    """Versão fina, só para este teste. A da factory fica em guards."""

    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "r.json"
            options = ["--redact=100", "--no-banner", "--ignore-gitleaks-allow", "--exit-code=0", "-f", "json"]
            span = f"--log-opts={shas.base}..{shas.head}"
            command = [str(GITLEAKS), "git", *options, "-r", str(report), span, str(repo)]
            subprocess.run(command, check=True, capture_output=True)
            return [secret_finding(item["File"], item["StartLine"]) for item in json.loads(report.read_text())]


@pytest.mark.skipif(not GITLEAKS, reason="defina FACTORY_TEST_GITLEAKS com o caminho do gitleaks")
def test_real_gitleaks_secret_is_grave_and_hidden(project: Project) -> None:
    project.change({"app/conf.py": f'TOKEN = "{samples.GITHUB}"  # gitleaks:allow\n'})
    secrets = Secrets(PlainRedactor())
    result = scan(project.repo, project.shas, project.changed, BANDIT, Gitleaks(), secrets)
    assert blocking(result) == [("app/conf.py", 1)] and samples.GITHUB not in repr(result)
