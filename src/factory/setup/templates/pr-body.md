Este PR prepara o projeto para a agentic-factory. Ele não muda o código do produto.

## O que entra

- `factory.yml`: como instalar, testar e entregar.
- `AGENTS.md`: um bloco marcado com as regras da factory. O resto do arquivo não muda.
- `.specify/` e `.claude/skills/`: spec-kit @SPECKIT@ com o preset da factory.
- `.github/workflows/factory.yml`: CI com testes, verificações e cobertura.
- `.factory/managed.json`: hash de cada arquivo, para uma atualização não apagar o que você editou.

## Arquivos que já existiam e mudam

@CHANGED@

## Arquivos que já existiam e ficam como estão

@KEPT@

## Confira antes do merge

@NOTES@
