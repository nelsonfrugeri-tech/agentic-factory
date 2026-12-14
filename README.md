# agentic-factory

Fábrica de software com agentes de IA, do discovery até a entrega local. Em construção.

Para instalar e usar, leia o [guia](docs/guide.md).

| Módulo | O que tem | Onde fica | Quem muda |
|---|---|---|---|
| [installer](installer/README.md) | o `curl` e a tela que instala, atualiza, conserta e tira | roda no Mac | a factory |
| [team-factory](team-factory/README.md) | agentes, skills e plugin da conversa | no Mac, fora do projeto | a factory |
| [spec-factory](spec-factory/README.md) | spec-kit do GitHub com os modelos da factory | no projeto | a factory entrega; a pessoa escreve as specs |
| [project-kit](project-kit/README.md) | `factory.yml`, CI e bloco no `AGENTS.md` | no projeto | a pessoa |
| [engine](src/factory/README.md) | MCP `builder-factory`, executor, registro, adaptadores e verificações | no Mac, fora do projeto | a factory |
| hub | login, versões e skills por MCP remoto | nuvem | entrega futura |

- [O que ela faz](specs/001-agentic-factory/spec.md)
- Entregas: [primeiro ciclo](specs/002-primeiro-ciclo/plan.md) e [módulos e instalador](specs/003-modulos-e-instalador/plan.md)
- [Contratos](docs/contracts.md) e [decisões](docs/decisions.md)
