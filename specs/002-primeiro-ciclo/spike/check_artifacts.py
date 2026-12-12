"""Completeness check: headings equal to the template, no placeholder, no empty section/cell, plan math.
usage: python3 -I check_artifacts.py FEATURE_DIR TEMPLATES_DIR USER_SPEC_MODEL
"""
import re
import sys
from pathlib import Path

feat, tdir, spec_model = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
problems: list[str] = []
HEAD = re.compile(r"^(#{1,6}) (.+)$", re.M)


def strip_code(t: str) -> str:
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", t)


def headings(t: str, level: int | None = None) -> list[str]:
    return [m.group(2) for m in HEAD.finditer(strip_code(t)) if level is None or len(m.group(1)) == level]


def placeholders(t: str) -> list[str]:
    t = strip_code(t)
    t = re.sub(r"\[[^\]\n]*\]\([^)\n]*\)", "", t)  # links
    t = re.sub(r"\[( |x|X)\]", "", t)  # checkboxes
    t = re.sub(r"\[(P|US\d+|AC-\d+)\]", "", t)
    return re.findall(r"\[[^\]\n]*\]", t) + re.findall(r"NEEDS CLARIFICATION|TODO|TBD|XXX", t)


def empty_sections(t: str) -> list[str]:
    t = strip_code(t)
    parts = re.split(r"^(#{1,6} .+)$", t, flags=re.M)
    out = []
    for i in range(1, len(parts), 2):
        body = parts[i + 1]
        nxt_is_child = i + 2 < len(parts) and len(parts[i + 2].strip()) == 0
        if not body.strip() and not (i + 2 < len(parts) and parts[i + 2] and False):
            out.append(parts[i].strip())
    return out


def empty_cells(t: str) -> list[str]:
    bad = []
    for line in strip_code(t).splitlines():
        if line.startswith("|") and not re.match(r"^\|[-| :]+\|$", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if any(c == "" for c in cells):
                bad.append(line[:80])
    return bad


def check(name: str, text: str, want: list[str] | None, level: int | None) -> None:
    got = headings(text, level)
    if want is not None and got != want:
        problems.append(f"{name}: headings differ\n   want={want}\n   got ={got}")
    for p in placeholders(text):
        problems.append(f"{name}: placeholder/marker left: {p}")
    for s in empty_sections(text):
        problems.append(f"{name}: empty section: {s}")
    for c in empty_cells(text):
        problems.append(f"{name}: empty table cell in: {c}")


spec = (feat / "spec.md").read_text()
plan = (feat / "plan.md").read_text()
tasks = (feat / "tasks.md").read_text()
check("spec.md", spec, headings(spec_model.read_text(), 3), 3)
spec_first = spec.splitlines()[:4]
for key in ("Status:", "Owner:", "Last updated:", "Parent:"):
    if not any(l.startswith(key) and l[len(key):].strip() for l in spec_first):
        problems.append(f"spec.md: header field missing/empty: {key}")
check("plan.md", plan, headings((tdir / "plan-template.md").read_text(), 2), 2)
if not re.match(r"# Plano técnico: \S", plan):
    problems.append("plan.md: title line differs from '# Plano técnico: <feature>'")
if not re.search(r"^Status: (rascunho|aprovado) · Revisão \d+ · \d{4}-\d{2}-\d{2} · Contrato: \[spec\.md\]\(spec\.md\) · Time e acessos: \[team-build\.md\]\(team-build\.md\)$", plan, re.M):
    problems.append("plan.md: Status line does not match the template shape")
if not re.search(r"^Gates escolhidos no form: review_gate = (manual|auto) · uat_gate = (manual|auto)$", plan, re.M):
    problems.append("plan.md: gates line missing or invalid")
check("tasks.md", tasks, headings((tdir / "tasks-template.md").read_text(), 2), 2)

# plan math
rows = re.findall(r"^\|(.+)\|$", plan.split("## Tarefas, modelos e estimativas")[1].split("## Limites")[0], re.M)
pess = 0.0
for r in rows:
    c = [x.strip() for x in r.split("|")]
    nums = [x.replace(",", ".") for x in c[-4:]]
    if all(re.fullmatch(r"\d+(\.\d+)?", n) for n in nums):
        o, p, q, e = map(float, nums)
        pess += q
        if abs((o + 4 * p + q) / 6 - e) > 0.06:
            problems.append(f"plan.md: Esperado wrong in row {c[0][:30]}: {e} vs {(o+4*p+q)/6:.2f}")
m = re.search(r"Tempo de agente antes de parar: (\d+)", plan)
if not m or abs(float(m.group(1)) - pess) > 0.5:
    problems.append(f"plan.md: Tempo de agente ({m and m.group(1)}) != sum of pessimistic ({pess})")

# AC coverage
acs = re.findall(r"^- \[[ x]\] (AC-\d+)", spec, re.M)
cov = tasks.split("## Cobertura dos critérios")[1] if "## Cobertura dos critérios" in tasks else ""
for ac in acs:
    if ac not in cov:
        problems.append(f"tasks.md: {ac} not in coverage table")
ids = re.findall(r"^- \[[ x]\] (T\d+)", tasks, re.M)
if ids != [f"T{i:03d}" for i in range(1, len(ids) + 1)]:
    problems.append(f"tasks.md: ids not sequential: {ids}")

print(f"spec ACs={len(acs)} tasks={len(ids)}")
print("PROBLEMS:" if problems else "COMPLETE: no placeholder, no empty field, headings match templates")
for p in problems:
    print(" -", p)
sys.exit(1 if problems else 0)
