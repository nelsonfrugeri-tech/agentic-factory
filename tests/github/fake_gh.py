"""Um `gh` falso. Guarda tudo em disco, lê os commits de um repositório git de verdade e anota cada escrita.

Pasta em FAKE_GH_DIR: `state.json`, `remote.git`, `effects.jsonl` e, para simular falhas, `fail.json`:
    [{"match": "POST .*/pulls$", "stderr": "HTTP 502", "after": true, "times": 1}]
`after`: a escrita acontece, e só a resposta se perde.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(os.environ["FAKE_GH_DIR"])
REMOTE = ROOT / "remote.git"
LOGIN = "pessoa"


class HttpError(Exception):
    pass


def git(*args: str, stdin: str | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "GitHub", f"GIT_{who}_EMAIL": "noreply@example.invalid"}
    done = subprocess.run(["git", "-C", str(REMOTE), *args], input=stdin, capture_output=True, text=True, env=env)
    if done.returncode:
        raise HttpError(f"gh: Not Found (HTTP 404) {done.stderr}")
    return done.stdout.strip()


def load() -> dict[str, Any]:
    return json.loads((ROOT / "state.json").read_text())


def save(state: dict[str, Any]) -> None:
    draft = ROOT / "state.json.tmp"
    draft.write_text(json.dumps(state, indent=1))
    draft.replace(ROOT / "state.json")


def record(kind: str, **data: object) -> None:
    with (ROOT / "effects.jsonl").open("a") as file:
        file.write(json.dumps({"kind": kind, **data}) + "\n")


def view(pr: dict[str, Any]) -> dict[str, Any]:
    if pr["merged_at"] is None:
        pr = {**pr, "head": {**pr["head"], "sha": git("rev-parse", "--verify", f"refs/heads/{pr['head']['ref']}")}}
    return pr


def answer(method: str, endpoint: str, body: dict[str, Any], state: dict[str, Any]) -> Any:
    url = urlsplit(endpoint)
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    if url.path == "user":
        return {"login": LOGIN}
    path = re.sub(r"^repos/[^/]+/[^/]+/?", "", url.path)
    if found := re.fullmatch(r"git/ref/heads/(.+)", path):
        return {"object": {"sha": git("rev-parse", "--verify", f"refs/heads/{unquote(found[1])}")}}
    if path == "pulls" and method == "GET":
        ref = query["head"].partition(":")[2]
        return [view(pr) for pr in state["prs"] if pr["head"]["ref"] == ref]
    if path == "pulls":
        if any(pr["head"]["ref"] == body["head"] and pr["state"] == "open" for pr in state["prs"]):
            raise HttpError("gh: A pull request already exists (HTTP 422)")
        number = len(state["prs"]) + 1
        pr = {
            "number": number, "state": "open", "merged_at": None, "merge_commit_sha": None, "title": body["title"],
            "body": body["body"], "html_url": f"https://github.com/o/r/pull/{number}",
            "head": {"ref": body["head"]}, "base": {"ref": body["base"]},
        }  # fmt: skip
        state["prs"].append(pr)
        record("pr_open", number=number, head=body["head"], title=body["title"])
        return view(pr)
    if found := re.fullmatch(r"pulls/(\d+)", path):
        pr = state["prs"][int(found[1]) - 1]
        if method == "PATCH":
            pr["body"] = body["body"]
            record("pr_body", number=pr["number"], body=body["body"])
        return view(pr)
    if found := re.fullmatch(r"pulls/(\d+)/merge", path):
        return merge(view(state["prs"][int(found[1]) - 1]), state["prs"][int(found[1]) - 1], body, state)
    if found := re.fullmatch(r"issues/(\d+)/comments", path):
        comments = state["comments"].setdefault(found[1], [])
        if method == "GET":
            return comments
        comments.append({"id": 1000 + len(comments), "body": body["body"], "user": {"login": LOGIN}})
        record("comment", pr=int(found[1]), body=body["body"])
        return comments[-1]
    if found := re.fullmatch(r"commits/(\w+)/check-runs", path):
        return {"check_runs": state["checks"].get(found[1], state["checks"].get("*", []))}
    if re.fullmatch(r"commits/\w+/status", path):
        return {"statuses": state.get("statuses", [])}
    if re.fullmatch(r"actions/jobs/\d+/logs", path):
        return state.get("log", "log do job\n").encode()
    if path == "actions/artifacts":
        return {"artifacts": state.get("artifacts", [])}
    if found := re.fullmatch(r"actions/artifacts/(\d+)/zip", path):
        return (ROOT / f"artifact-{found[1]}.zip").read_bytes()
    if path == "":
        if method == "PATCH":
            state["repo"] |= body
            record("repo", **body)
        return state["repo"]
    if found := re.fullmatch(r"branches/([^/]+)/protection(/required_status_checks)?", path):
        return protection(method, found[2] is not None, body, state)
    raise HttpError(f"gh: Not Found (HTTP 404) {method} {path}")


def merge(seen: dict[str, Any], pr: dict[str, Any], body: dict[str, Any], state: dict[str, Any]) -> Any:
    if state.get("merge_refused"):
        raise HttpError("gh: Pull Request is not mergeable (HTTP 405)")
    if seen["head"]["sha"] != body["sha"]:
        raise HttpError("gh: Head branch was modified (HTTP 409)")
    base = f"refs/heads/{pr['base']['ref']}"
    tip = git("rev-parse", base)
    tree = git("merge-tree", "--write-tree", tip, body["sha"])
    sha = git("commit-tree", tree, "-p", tip, "-m", pr["title"])
    git("update-ref", base, sha, tip)
    pr |= {"state": "closed", "merged_at": "2026-12-12T00:00:00Z", "merge_commit_sha": sha}
    pr["head"]["sha"] = body["sha"]
    record("merge", number=pr["number"], sha=body["sha"], merge_sha=sha)
    return {"merged": True, "sha": sha}


def protection(method: str, checks: bool, body: dict[str, Any], state: dict[str, Any]) -> Any:
    if state.get("no_protection"):
        raise HttpError("gh: Upgrade to GitHub Pro or make this repository public (HTTP 403)")
    if method == "GET" and state.get("protection") is None:
        raise HttpError("gh: Branch not protected (HTTP 404)")
    if method == "PUT":
        state["protection"] = body
        record("protection", **body)
    if method == "PATCH" and checks:
        state["protection"]["required_status_checks"] = body
        record("protection_checks", **body)
    return state["protection"]


def failure(request: str) -> dict[str, Any] | None:
    path = ROOT / "fail.json"
    rules = json.loads(path.read_text()) if path.exists() else []
    for rule in rules:
        if rule.get("times", 1) > 0 and re.search(rule["match"], request):
            rule["times"] = rule.get("times", 1) - 1
            path.write_text(json.dumps(rules))
            return rule
    return None


def main(args: list[str]) -> int:
    if args[:2] == ["auth", "status"]:
        return 1 if load().get("logged_out") else 0
    method, endpoint, body, slurp = "GET", "", {}, False
    rest = iter(args[1:])
    for arg in rest:
        if arg == "--method":
            method = next(rest)
        elif arg == "--input":
            next(rest)
            body = json.loads(sys.stdin.read())
        elif arg == "--slurp":
            slurp = True
        elif arg != "--paginate":
            endpoint = arg
    with (ROOT / "calls.log").open("a") as file:
        file.write(f"{method} {endpoint}\n")
    failed = failure(f"{method} {endpoint}")
    if failed and not failed.get("after"):
        print(failed["stderr"], file=sys.stderr)
        return 1
    state = load()
    try:
        result = answer(method, endpoint, body, state)
    except HttpError as error:
        print(error, file=sys.stderr)
        return 1
    if method != "GET":
        save(state)
    if failed:
        print(failed["stderr"], file=sys.stderr)
        return 1
    if isinstance(result, bytes):
        sys.stdout.buffer.write(result)
    else:
        print(json.dumps([result] if slurp else result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
