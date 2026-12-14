"""Os arquivos do plugin da conversa: o MCP da factory, o architect-factory e as skills que ele lista.

Só monta o conteúdo. Quem grava, registra e confere é o instalador.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

import yaml

from factory.contracts import PermanentError
from factory.setup.harnesses import SERVER

MARKETPLACE: Final = "agentic-factory"
PLUGIN: Final = "agentic-factory"  # as tools ficam mcp__plugin_<PLUGIN>_<SERVER>__<tool>
AGENT: Final = "architect-factory"  # a persona da conversa; `architect`, sem sufixo, é um especialista
AGENT_FILE: Final = f"team-factory/agents/{AGENT}.md"
SCOPE_PREFIX: Final = "Only during a factory discovery. "
MAX_DESCRIPTION: Final = 1024  # limite do padrão Agent Skills, o mesmo que tests/skills confere no kit
OWN_SKILL: Final = "discovery"  # a skill da conversa não leva o prefixo

_SKILL_NAME: Final = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_WIDE: Final = 1_000_000  # sem quebra de linha no YAML gerado


def plugin_files(assets: Path, command: str, home: Path, version: str) -> dict[str, bytes]:
    """Arquivos do plugin, com chaves relativas a claude-plugin/. Não grava nada."""
    if not Path(command).is_absolute() or not home.is_absolute():
        raise PermanentError("o plugin da conversa precisa do caminho completo do programa factory e de FACTORY_HOME")
    if not version.strip():
        raise PermanentError("o plugin da conversa precisa da versão do pacote")
    header, body = _split(_read(assets / AGENT_FILE), AGENT_FILE)
    fields = _fields(header, AGENT_FILE)
    skills = _skill_names(fields.get("skills"))
    files = {
        ".claude-plugin/marketplace.json": _json(
            {
                "name": MARKETPLACE,
                "description": "Factory instalada neste Mac",
                "owner": {"name": MARKETPLACE},
                "plugins": [{"name": PLUGIN, "source": f"./{PLUGIN}"}],
            }
        ),
        f"{PLUGIN}/.claude-plugin/plugin.json": _json(
            {"name": PLUGIN, "version": version, "description": "Conversa com a agentic-factory"}
        ),
        f"{PLUGIN}/.mcp.json": _json(
            {"mcpServers": {SERVER: {"command": command, "args": ["mcp"], "env": {"FACTORY_HOME": str(home)}}}}
        ),
        f"{PLUGIN}/agents/{AGENT}.md": _agent(fields, body),
    }
    for skill in skills:
        files |= _skill_files(assets, skill)
    return dict(sorted(files.items()))


def _agent(fields: dict[str, object], body: str) -> bytes:
    """Sem `tools`: na conversa valem as permissões da pessoa."""
    kept = {name: value for name, value in fields.items() if name != "tools"}
    return f"---\n{_yaml(kept)}---\n{body}".encode()


def _skill_files(assets: Path, skill: str) -> dict[str, bytes]:
    source = assets / "team-factory" / "skills" / skill
    label = f"team-factory/skills/{skill}"
    text = _read(source / "SKILL.md", f"{label}/SKILL.md")
    files = {
        f"{PLUGIN}/skills/{skill}/{relative.as_posix()}": path.read_bytes()
        for path in sorted(source.rglob("*"))
        if path.is_file() and _shipped(relative := path.relative_to(source))
    }
    if skill != OWN_SKILL:
        files[f"{PLUGIN}/skills/{skill}/SKILL.md"] = _scoped(text, label).encode()
    return files


def _shipped(relative: Path) -> bool:
    hidden = any(part.startswith(".") or part == "__pycache__" for part in relative.parts)
    return not hidden and relative.parts[0] != "evals" and relative.suffix != ".pyc"


def _scoped(text: str, label: str) -> str:
    """Põe SCOPE_PREFIX na description da skill. O resto do arquivo fica como está."""
    header, body = _split(text, f"{label}/SKILL.md")
    description = _fields(header, f"{label}/SKILL.md").get("description")
    if not isinstance(description, str) or not description.strip():
        raise PermanentError(f"{label}/SKILL.md não tem description; reinstale a factory")
    if description.startswith(SCOPE_PREFIX):
        return text
    scoped = SCOPE_PREFIX + description
    if len(scoped) > MAX_DESCRIPTION:
        raise PermanentError(
            f"{label}/SKILL.md: a description com o prefixo tem {len(scoped)} caracteres; o limite é {MAX_DESCRIPTION}"
        )
    lines = header.splitlines(keepends=True)
    found = [index for index, line in enumerate(lines) if line.startswith("description:")]
    if len(found) != 1:
        raise PermanentError(f"{label}/SKILL.md: esperava uma só linha `description:`; reinstale a factory")
    end = found[0] + 1
    while end < len(lines) and lines[end][:1].isspace():
        end += 1
    lines[found[0] : end] = [_yaml({"description": scoped})]
    result = f"---\n{''.join(lines)}---\n{body}"
    if _fields(_split(result, label)[0], label).get("description") != scoped:
        raise PermanentError(f"{label}/SKILL.md: não consegui pôr o prefixo na description")
    return result


def _skill_names(value: object) -> list[str]:
    names = value if isinstance(value, list) else []
    if not names or not all(isinstance(name, str) and _SKILL_NAME.fullmatch(name) for name in names):
        raise PermanentError(f"{AGENT_FILE}: `skills` deve listar nomes de skill; reinstale a factory")
    return [str(name) for name in dict.fromkeys(names)]


def _read(path: Path, label: str | None = None) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        name = label or f"team-factory/agents/{path.name}"
        raise PermanentError(f"falta {name} ou ele está ilegível; reinstale a factory") from error


def _split(text: str, label: str) -> tuple[str, str]:
    parts = text.split("---\n", 2)
    if len(parts) != 3 or parts[0] != "":
        raise PermanentError(f"{label} está sem o bloco de cabeçalho; reinstale a factory")
    return parts[1], parts[2]


def _fields(header: str, label: str) -> dict[str, object]:
    try:
        fields = yaml.safe_load(header)
    except yaml.YAMLError as error:
        raise PermanentError(f"{label} tem cabeçalho inválido; reinstale a factory") from error
    if not isinstance(fields, dict):
        raise PermanentError(f"{label} tem cabeçalho inválido; reinstale a factory")
    return fields


def _yaml(value: dict[str, object]) -> str:
    return yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=_WIDE)


def _json(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()
