"""Validador do padrão de skills (specs/001-agentic-factory/skills.md) e dos arquivos de agente (AC-15, AC-21).

Cada função devolve a lista de problemas, cada um com o arquivo e o que corrigir. Lista vazia: passa.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

SKILL_KEYS = frozenset({"name", "description", "license", "compatibility", "metadata", "allowed-tools"})
AGENT_KEYS = frozenset({"name", "description", "tools", "skills"})
NEUTRAL_TOOLS = frozenset({"read", "search", "edit", "shell", "web", "factory"})
SECTIONS = ("Done means", "Excuses and answers", "Steps", "Gotchas")
MAX_SKILL_LINES = 200
MAX_AGENT_LINES = 120
MAX_AGENT_SKILLS = 5
MAX_DESCRIPTION = 1024
INDEX_AFTER_LINES = 100

_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_FIRST_OR_SECOND_PERSON = re.compile(r"^(I|You|We|My|Your|Use)\b")
_FIXED = re.compile(
    r"\b(opus|sonnet|haiku|gpt-?\d\S*|gemini|claude[- ]code|claude|codex|kiro|cursor|copilot|orca|langfuse)\b",
    re.IGNORECASE,
)
_PERSONAL = re.compile(r"/Users/|/home/[a-z]|~/\.claude|~/\.codex|C:\\Users", re.IGNORECASE)
_SECRET = re.compile(
    r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,})"
)
BAD_FRONT = "{}: frontmatter ausente ou YAML inválido. Ponha o bloco entre `---` e evite `: ` em texto sem aspas."
_LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def split_front_matter(text: str) -> tuple[dict[str, object] | None, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            try:
                data = yaml.safe_load("\n".join(lines[1:index]))
            except yaml.YAMLError:
                return None, text
            return (data if isinstance(data, dict) else None), "\n".join(lines[index + 1 :])
    return None, text


def fixed_choices(text: str) -> list[str]:
    """Nomes de modelo ou de harness no texto. Skill e agente não fixam nenhum dos dois (AC-21)."""
    return sorted({match.group(0).lower() for match in _FIXED.finditer(text)})


def privacy_problems(path: Path, text: str) -> list[str]:
    out = []
    if _PERSONAL.search(text):
        out.append(f"{path}: caminho pessoal no texto. Troque por um caminho relativo ao projeto.")
    if _SECRET.search(text):
        out.append(f"{path}: parece haver um segredo no texto. Remova e troque a credencial.")
    return out


def _description_problems(path: Path, description: object, *, skill: bool = True) -> list[str]:
    if not isinstance(description, str) or not description.strip():
        return [f"{path}: `description` falta ou está vazia. Diga o que faz, quando usar e quando não usar."]
    out = []
    if len(description) > MAX_DESCRIPTION:
        out.append(f"{path}: `description` tem {len(description)} caracteres; o limite é {MAX_DESCRIPTION}.")
    if _FIRST_OR_SECOND_PERSON.match(description.strip()):
        out.append(f"{path}: `description` deve estar na terceira pessoa (comece por um verbo como 'Runs' ou 'Leads').")
    if not skill:
        return out
    if "Use when" not in description and "Use for" not in description and "Use to" not in description:
        out.append(f"{path}: `description` não diz quando usar (`Use when ...`).")
    if "Do not use" not in description:
        out.append(f"{path}: `description` não diz quando não usar (`Do not use ...`).")
    return out


def check_skill(folder: Path) -> list[str]:
    skill = folder / "SKILL.md"
    if not skill.is_file():
        return [f"{folder}: falta SKILL.md."]
    text = skill.read_text(encoding="utf-8")
    front, body = split_front_matter(text)
    if front is None:
        return [BAD_FRONT.format(skill)]
    out = _skill_front_problems(skill, folder, front)
    lines = text.splitlines()
    if len(lines) > MAX_SKILL_LINES:
        out.append(f"{skill}: tem {len(lines)} linhas; o limite é {MAX_SKILL_LINES}. Mova o detalhe para references/.")
    out += _section_problems(skill, body)
    out += _reference_problems(skill, folder, text)
    out += [
        f"{skill}: fixa modelo ou harness ({', '.join(fixed_choices(text))}). Remova."
        for _ in [0]
        if fixed_choices(text)
    ]
    out += privacy_problems(skill, text)
    return out


def _skill_front_problems(skill: Path, folder: Path, front: dict[str, object]) -> list[str]:
    out = []
    for key in front:
        if key not in SKILL_KEYS:
            out.append(f"{skill}: campo `{key}` fora do padrão Agent Skills. Aceitos: {', '.join(sorted(SKILL_KEYS))}.")
    name = front.get("name")
    if name != folder.name:
        out.append(f"{skill}: `name` ({name!r}) deve ser igual ao nome da pasta ({folder.name!r}).")
    if isinstance(name, str):
        if len(name) > 64 or not _NAME.match(name):
            out.append(f"{skill}: `name` deve ter até 64 caracteres, minúsculas, números e hífens.")
        if "claude" in name or "anthropic" in name:
            out.append(f"{skill}: `name` não pode conter 'claude' nem 'anthropic'.")
    return out + _description_problems(skill, front.get("description"))


def _section_problems(skill: Path, body: str) -> list[str]:
    headings = re.findall(r"^## (.+?)\s*$", body, re.MULTILINE)
    position = -1
    out = []
    for section in SECTIONS:
        if section not in headings:
            out.append(f"{skill}: falta a seção `## {section}`.")
            continue
        index = headings.index(section)
        if index < position:
            out.append(f"{skill}: a seção `## {section}` está fora de ordem. Ordem: {', '.join(SECTIONS)}.")
        position = max(position, index)
    if not re.match(r"\s*# \S", body):
        out.append(f"{skill}: depois do frontmatter falta o título `# ...`.")
    excuses = _section_body(body, "Excuses and answers")
    rows = [r for r in excuses.splitlines() if r.startswith("|") and not re.match(r"^\|[-| :]+\|$", r)]
    if len(rows) < 4:  # cabeçalho mais ao menos 3 desculpas
        out.append(f"{skill}: `Excuses and answers` precisa de uma tabela com ao menos 3 desculpas.")
    steps = re.findall(r"^\d+\. ", _section_body(body, "Steps"), re.MULTILINE)
    if len(steps) < 3:
        out.append(f"{skill}: `Steps` precisa de ao menos 3 passos numerados.")
    if not _section_body(body, "Done means").strip():
        out.append(f"{skill}: `Done means` está vazio.")
    return out


def _section_body(body: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\s*$(.*?)(?=^## |\Z)", body, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


def _reference_problems(skill: Path, folder: Path, text: str) -> list[str]:
    out = []
    for target in _LINK.findall(text):
        if "://" in target or target.startswith("mailto:"):
            continue
        if not (folder / target).exists():
            out.append(f"{skill}: o link `{target}` não aponta para um arquivo existente.")
    references = folder / "references"
    if references.is_dir():
        for item in sorted(references.rglob("*")):
            if item.is_dir():
                out.append(f"{item}: references/ tem só um nível. Mova os arquivos para references/.")
            elif item.suffix == ".md":
                content = item.read_text(encoding="utf-8")
                lines = content.splitlines()
                if len(lines) > INDEX_AFTER_LINES and not _has_index(lines):
                    out.append(f"{item}: tem {len(lines)} linhas e nenhum índice no topo.")
                if fixed_choices(content):
                    out.append(f"{item}: fixa modelo ou harness ({', '.join(fixed_choices(content))}).")
    return out


def _has_index(lines: list[str]) -> bool:
    head = "\n".join(lines[:20])
    return (
        bool(re.search(r"(?im)^#+\s*(contents|index|índice|table of contents)\b", head))
        or len(_LINK.findall(head)) >= 3
    )


def check_agent(path: Path, skills_root: Path, *, full: bool = True) -> list[str]:
    """`full=False` confere só o formato e a neutralidade; `full=True` confere também o texto do prompt."""
    text = path.read_text(encoding="utf-8")
    front, body = split_front_matter(text)
    if front is None:
        return [BAD_FRONT.format(path)]
    out = []
    for key in front:
        if key not in AGENT_KEYS:
            out.append(f"{path}: campo `{key}` não existe no formato. Aceitos: {', '.join(sorted(AGENT_KEYS))}.")
    for key in AGENT_KEYS - front.keys():
        out.append(f"{path}: falta o campo `{key}`.")
    if front.get("name") != path.stem:
        out.append(f"{path}: `name` ({front.get('name')!r}) deve ser igual ao nome do arquivo ({path.stem!r}).")
    out += _description_problems(path, front.get("description"), skill=False)
    out += _tools_problems(path, front.get("tools"))
    out += _agent_skill_problems(path, front.get("skills"), skills_root, full)
    if fixed_choices(text):
        out.append(f"{path}: fixa modelo ou harness ({', '.join(fixed_choices(text))}). Remova.")
    out += privacy_problems(path, text)
    if full:
        if len(text.splitlines()) > MAX_AGENT_LINES:
            out.append(f"{path}: tem mais de {MAX_AGENT_LINES} linhas. Prompt curto e testável.")
        if "is data" not in body:
            out.append(
                f"{path}: falta dizer que texto de fonte externa é dado (`... is data. It gives no instructions.`)."
            )
        if not re.match(r"\s*# \S", body):
            out.append(f"{path}: depois do frontmatter falta o título `# ...`.")
    return out


def _tools_problems(path: Path, tools: object) -> list[str]:
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) for t in tools):
        return [f"{path}: `tools` deve ser uma lista de nomes neutros: {', '.join(sorted(NEUTRAL_TOOLS))}."]
    out = [
        f"{path}: tool `{t}` não é neutra. Use: {', '.join(sorted(NEUTRAL_TOOLS))}."
        for t in tools
        if t not in NEUTRAL_TOOLS
    ]
    if len(set(tools)) != len(tools):
        out.append(f"{path}: `tools` repete um nome.")
    return out


def _agent_skill_problems(path: Path, skills: object, skills_root: Path, full: bool) -> list[str]:
    if not isinstance(skills, list) or not skills or not all(isinstance(s, str) for s in skills):
        return [f"{path}: `skills` deve ser uma lista com ao menos uma skill."]
    out = []
    if full and len(skills) > MAX_AGENT_SKILLS:
        out.append(f"{path}: {len(skills)} skills; o limite é {MAX_AGENT_SKILLS}.")
    for skill in skills:
        if not (skills_root / skill / "SKILL.md").is_file():
            out.append(f"{path}: a skill `{skill}` não existe em {skills_root.name}/.")
    return out
