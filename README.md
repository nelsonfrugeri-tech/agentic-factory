# agentic-factory

Fábrica de software com agentes de IA, da ideia até uma branch pronta no seu repositório. Em construção.

Para instalar e usar, leia o [guia](docs/guide.md).

| Módulo | O que tem | Onde fica | Quem muda |
|---|---|---|---|
| [installer](installer/README.md) | o `curl` e a tela que instala, atualiza, conserta e tira | roda no Mac | a factory |
| [team-factory](team-factory/README.md) | agentes, skills e plugin da conversa | no Mac, fora do projeto | a factory |
| [spec-factory](spec-factory/README.md) | spec-kit oficial com o preset da factory | no projeto | a factory entrega; a pessoa escreve as specs |
| [engine](src/factory/README.md) | MCP `builder-factory`, executor, registro, adaptadores e verificações | no Mac, fora do projeto | a factory |
| hub | login, versões e skills por MCP remoto | nuvem | entrega futura |

- [O que ela faz](specs/001-agentic-factory/spec.md)
- Entregas: [primeiro ciclo](specs/002-primeiro-ciclo/plan.md), [módulos e instalador](specs/003-modulos-e-instalador/plan.md)
  e [builder-factory e architect-factory](specs/004-builder-e-architect/plan.md). A 004 substitui em parte as três
  anteriores; a tabela "O que substitui" da [spec dela](specs/004-builder-e-architect/spec.md) diz o que vale hoje.
- [Contratos](docs/contracts.md) e [decisões](docs/decisions.md)
