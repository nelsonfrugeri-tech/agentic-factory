## agentic-factory

Este projeto é trabalhado pela agentic-factory. O `factory.yml` diz como instalar, testar e entregar.

| Ação | Comando |
|---|---|
| Instalar | `@INSTALL@` |
| Testar | `@TEST@` |
@CHECKS@

- Specs, planos e tarefas ficam em `specs/`, feitos com o spec-kit @SPECKIT@ e o preset da factory.
- Antes de usar as skills `speckit-*`, defina no terminal:
  `export SPECKIT_PYTHON_EXECUTABLE="${FACTORY_HOME:-$HOME/.agentic-factory}/@PYTHON@"`
- Não mude `factory.yml`, `.github/`, `.factory/` nem este bloco durante uma feature: a factory para e pergunta.
- Nenhum agente faz push, merge ou deploy. A factory faz, depois dos gates.
