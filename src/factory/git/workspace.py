"""Git local: sem rede, sem credencial e sem rodar nada que o repositório ou a conta da pessoa configure.

Na pasta da pessoa, a pasta de trabalho, o índice, HEAD e as branches dela são só leitura.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from factory.contracts import PermanentError, ShaPair, TransientError
from factory.git.project import locate_project
from factory.git.safe_git import IDENTITY, WRITABLE_PREFIX, SafeGit, checked
from factory.git.snapshot import replacing, write_change

# factory/<run>-<etapa>: o worktree de um verificador. A branch do run, sem o sufixo, é a entrega.
_AUXILIARY: Final = re.compile(rf"{WRITABLE_PREFIX}r-\d{{8}}-[0-9a-z]+-[0-9a-z]+(?:-[0-9a-z]+)*")
_REGULAR: Final = ("100644", "100755")


class GitWorkspace:
    def __init__(self, git: str = "git") -> None:
        self._git = SafeGit(git)

    def locate_project(self, path: Path) -> tuple[Path, str]:
        return locate_project(self._git, path)

    def head(self, worktree: Path) -> str:
        return self._git.text(worktree, "rev-parse", "--verify", "HEAD").strip()

    def branch_head(self, repo: Path, branch: str) -> str | None:
        # A lista traz o nome gravado: `rev-parse` aceitaria `main~1` e, no Mac, `Main`.
        rows = self._git.text(repo, "for-each-ref", "--format=%(refname) %(objectname)", f"refs/heads/{branch}")
        found = dict(row.split(" ") for row in rows.splitlines())
        return found.get(f"refs/heads/{branch}")

    def current_branch(self, repo: Path) -> str | None:
        args = ("symbolic-ref", "--quiet", "HEAD")
        done = self._git.run(repo, *args)
        if done.code == 1:  # HEAD solto
            return None
        return checked(done, args).text.strip().removeprefix("refs/heads/")

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool:
        listing = self._git.text(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        prefixes = [name.rstrip("/") for name in ignore]
        for entry in filter(None, listing.split("\0")):
            path = entry[3:].rstrip("/")
            if not any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes):
                return False
        return True

    def uncommitted(self, worktree: Path) -> Sequence[str]:
        """Só arquivos que o git já acompanha: o que não é rastreado não vai no push."""
        listing = self._git.text(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames")
        return [entry[3:] for entry in listing.split("\0") if entry]

    def file_at(self, worktree: Path, sha: str, name: str) -> bytes | None:
        """O arquivo como está no commit. None se ele não existe ali ou não é um arquivo comum."""
        entry = self._git.text(worktree, "ls-tree", "-z", "--full-tree", sha, "--", f":(literal){name}")
        mode, _, rest = entry.partition(" ")
        kind, _, rest = rest.partition(" ")
        if kind != "blob" or mode not in _REGULAR:
            return None
        blob = rest.partition("\t")[0]
        return checked(self._git.run(worktree, "cat-file", "blob", blob), ("cat-file",)).out

    def files_at(self, repo: Path, sha: str) -> Sequence[str]:
        listing = self._git.text(repo, "ls-tree", "-r", "-z", "--name-only", "--full-tree", sha)
        return sorted(path for path in listing.split("\0") if path)

    def changed_paths(self, worktree: Path, shas: ShaPair) -> Sequence[str]:
        listing = self._git.text(
            worktree, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", f"{shas.base}...{shas.head}", "--"
        )
        return [path for path in listing.split("\0") if path]

    def snapshot(self, repo: Path, shas: ShaPair, out_dir: Path) -> Sequence[str]:
        # De dentro do .git, o git não lê o `.gitattributes` da pasta de trabalho, que pode esconder linhas do diff.
        inside = Path(self._git.text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip("\n"))
        with replacing(out_dir) as draft:
            return write_change(lambda *args: checked(self._git.run(inside, *args), args).out, shas, draft)

    def commit_files(self, repo: Path, parent: str, files: Mapping[str, bytes], branch: str, message: str) -> str:
        """O commit é montado em um índice temporário. A data vem de `parent`: mesmo pedido, mesmo SHA."""
        if not branch.startswith(WRITABLE_PREFIX):
            raise PermanentError(f"a factory só cria branches em {WRITABLE_PREFIX}")
        for name in files:
            _parts(name)
        with tempfile.TemporaryDirectory(prefix="factory-index-") as folder:
            index = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
            self._git.text(repo, "read-tree", parent, env=index)
            modes = {}
            for row in self._git.text(repo, "ls-files", "--stage", "-z", env=index).split("\0"):
                about, _, name = row.partition("\t")  # "<modo> <blob> <estágio>\t<caminho>"
                modes[name] = about.partition(" ")[0]
            # Sem isto, gravar `a/b` apagaria do commit um arquivo `a` da pessoa, e vice-versa.
            taken = {*modes, *files}
            if both := taken & {str(folder) for name in taken for folder in PurePosixPath(name).parents}:
                raise PermanentError(f"{min(both)} seria arquivo e pasta ao mesmo tempo; nada foi gravado")
            rows = []
            for name, content in files.items():
                blob = self._git.text(repo, "hash-object", "-w", "--stdin", stdin=content).strip()
                new = "100755" if content.startswith(b"#!") else "100644"
                rows.append(f"{modes[name] if modes.get(name) in _REGULAR else new} {blob}\t{name}\0")
            self._git.text(repo, "update-index", "-z", "--index-info", env=index, stdin="".join(rows).encode())
            tree = self._git.text(repo, "write-tree", env=index).strip()
        seconds = self._git.text(repo, "rev-list", "--max-count=1", "--timestamp", parent).split(" ")[0]
        dates = dict.fromkeys(("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"), f"{seconds} +0000")
        made = self._git.text(repo, "commit-tree", tree, "-p", parent, "-m", message, env={**IDENTITY, **dates})
        self._create_branch(repo, branch, made.strip())
        return made.strip()

    def _create_branch(self, repo: Path, branch: str, sha: str) -> None:
        """O valor antigo vazio faz o próprio git recusar se a branch já existe, mesmo criada neste instante."""
        args = ("update-ref", f"refs/heads/{branch}", sha, "")
        done = self._git.run(repo, *args, env=IDENTITY)
        if done.ok:
            return
        current = self.branch_head(repo, branch)
        if current == sha:  # uma repetição, ou o mesmo pedido em outro processo
            return
        if current is not None:
            raise PermanentError(f"a branch {branch} já existe em outro commit; nada foi reescrito")
        parent = WRITABLE_PREFIX.rstrip("/")
        if self.branch_head(repo, parent) is not None:
            raise PermanentError(
                f"há uma branch chamada `{parent}`, e o Git não aceita `{branch}` junto com ela. Renomeie a sua."
            )
        checked(done, args)

    def start_repository(self, path: Path, message: str) -> str:
        found = self._git.run(path, "rev-parse", "--git-dir")
        if not found.ok:
            if "not a git repository" not in found.err:
                checked(found, ("rev-parse",))
            if os.path.lexists(path / ".git"):
                raise PermanentError(f"há um .git em {path} que o Git não reconhece; a factory não mexe nele")
            self._git.text(path, "init", "--quiet", "--initial-branch=main")
        _, first = self.locate_project(path)  # recusa subpasta de outro projeto, com a explicação
        branch = self.current_branch(path)
        if first or branch is None:
            return self.head(path)
        tree = self._git.text(path, "hash-object", "-t", "tree", "-w", "--stdin").strip()
        sha = self._git.text(path, "commit-tree", tree, "-m", message, env=IDENTITY).strip()
        self._create_branch(path, branch, sha)
        return sha

    def discard_worktree(self, repo: Path, worktree: Path, branch: str) -> None:
        if not _AUXILIARY.fullmatch(branch):
            raise PermanentError(f"{branch} não é uma branch auxiliar da factory; nada foi apagado")
        wanted = (worktree.resolve(), f"refs/heads/{branch}")
        found = [item for item in self._worktrees(repo) if item[0] == wanted[0] or item[1] == wanted[1]]
        if found and found != [wanted]:
            raise PermanentError(f"{worktree} não é o worktree da branch {branch}; nada foi apagado")
        if found:
            self._git.text(repo, "worktree", "remove", "--force", str(wanted[0]))
        head = self.branch_head(repo, branch)
        if head is not None:
            self._git.text(repo, "update-ref", "-d", wanted[1], head)

    def _worktrees(self, repo: Path) -> list[tuple[Path, str]]:
        """(pasta, branch) de cada worktree; "" com HEAD solto."""
        found = []
        for block in self._git.text(repo, "worktree", "list", "--porcelain", "-z").split("\0\0"):
            about = dict(row.partition(" ")[::2] for row in block.split("\0"))
            if "worktree" in about:
                found.append((Path(about["worktree"]).resolve(), about.get("branch", "")))
        return found

    def commit_frozen_spec(self, worktree: Path, files: Mapping[str, Path]) -> str:
        """Grava os documentos aprovados na branch. Se já estão lá, devolve o head atual."""
        for name, source in files.items():
            _write_inside(worktree, name, source.read_bytes())
        self._git.text(worktree, "add", "--force", "--", *files)
        same = self._git.run(worktree, "diff", "--cached", "--quiet", "HEAD", "--", *files)
        if not same.ok:
            message = "docs: freeze the approved spec"
            self._git.text(worktree, "commit", "--quiet", "--message", message, "--", *files, env=IDENTITY)
        return self.head(worktree)

    def merge_base_into(self, worktree: Path, base_sha: str) -> str | None:
        self._own_branch(worktree)
        self._undo_merge(worktree)  # sobra de uma junção interrompida
        if not self._git.run(worktree, "cat-file", "-e", f"{base_sha}^{{commit}}").ok:
            raise PermanentError(f"o commit {base_sha[:12]} não está no repositório local")
        if self._git.run(worktree, "merge-base", "--is-ancestor", base_sha, "HEAD").ok:
            return self.head(worktree)
        merged = self._git.run(worktree, "merge", "--no-edit", "--quiet", base_sha, env=IDENTITY)
        if merged.code is None:
            self._undo_merge(worktree)
            raise TransientError("a junção com a base passou do tempo")
        if not merged.ok:
            self._undo_merge(worktree)
            return None
        return self.head(worktree)

    def _own_branch(self, worktree: Path) -> None:
        """O worktree está numa branch `factory/…` que é ela mesma, e não um apelido para a branch da pessoa.

        Uma `refs/heads/factory/<run>` simbólica apontando para a `main` faria a junção avançar a `main`.
        """
        args = ("symbolic-ref", "--quiet", "--no-recurse", "HEAD")
        done = self._git.run(worktree, *args)
        name = checked(done, args).text.strip() if done.code != 1 else ""
        if not name.startswith(f"refs/heads/{WRITABLE_PREFIX}"):
            raise PermanentError(f"o worktree {worktree} não está numa branch da factory; nada foi juntado")
        rows = self._git.text(worktree, "for-each-ref", "--format=%(refname)%00%(symref)", name).splitlines()
        target = dict(row.partition("\0")[::2] for row in rows).get(name)
        if target is None:
            raise PermanentError(f"a branch {name.removeprefix('refs/heads/')} não existe; nada foi juntado")
        if target:
            raise PermanentError(
                f"a branch {name.removeprefix('refs/heads/')} é uma referência simbólica para {target}; "
                "a factory não junta nada nela"
            )

    def _undo_merge(self, worktree: Path) -> None:
        if self._git.run(worktree, "rev-parse", "--quiet", "--verify", "MERGE_HEAD").ok:
            checked(self._git.run(worktree, "merge", "--abort"), ("merge",))


def _parts(name: str) -> tuple[str, ...]:
    parts = PurePosixPath(name).parts
    plain = "/".join(parts) == name and "\0" not in name
    if not parts or not plain or name.startswith("/") or {"..", ".git"} & {part.lower() for part in parts}:
        raise PermanentError(f"caminho inválido: {name!a}")
    return parts


def _write_inside(root: Path, name: str, content: bytes) -> None:
    """Escreve sem seguir link: uma pasta trocada por link levaria o arquivo para fora do worktree."""
    parts = _parts(name)
    folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, dir_fd=folder)
            inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = inner
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        with os.fdopen(os.open(parts[-1], flags, 0o644, dir_fd=folder), "wb") as file:
            file.write(content)
    except OSError as error:
        raise PermanentError(f"não consegui gravar {name} no worktree: {error.strerror}") from error
    finally:
        os.close(folder)
