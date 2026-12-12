# Teste: agente sem pedidos de permissão, dentro da proteção

A lista de sites foi trocada por leitura livre. Ver [spike-reviewer-security-local.md](spike-reviewer-security-local.md).

2026-12-12 · macOS · Claude Code · modelo Haiku · projetos descartáveis, um deles dentro da home

| Pergunta | Resultado |
|---|---|
| O agente trabalha sem parar para pedir permissão | passou: nenhuma execução ficou esperando |
| Site da lista abre, e site de fora é negado na hora | passou, com um hook da factory |
| Instalar dependência da fonte oficial | passou |
| Barrar versão vulnerável, inclusive indireta | passou, no protótipo [verify_lock.py](spike/verify_lock.py) |
| Barrar versão retirada, recente demais, de outra fonte ou com hash trocado | passou |
| Sem rede, o verificador reprova | passou |
| Retomar a conversa com um acesso novo | passou, com a memória preservada |
| Abrir serviço local por socket de arquivo | passou |
| Abrir serviço em porta de rede só para o agente | **falhou**: libera todas as portas locais, inclusive o Langfuse |
| Commit em worktree real dentro da home | passou |

O que aprendemos:

- O Claude Code tem sites pré-aprovados. Só a lista não basta: o hook [webfetch_gate.py](spike/webfetch_gate.py)
  nega o que não está nela.
- Liberar um site para leitura também o libera para o terminal. A configuração nega esses sites ali.
- `UV_NO_BUILD` não cobre `uv pip install` de um arquivo local. A barreira é o verificador, fora do agente.
- `permission_denials` não mostra bloqueio de rede do terminal. A factory precisa ler também os avisos do
  sandbox para saber que faltou um acesso.
- O agente precisa de worktree: com o repositório principal, a configuração bloqueia o commit.

Limite: programa que só funciona em porta de rede, como um site no navegador, precisa ser aberto pela
factory, que libera só aquela porta. Ainda não há teste completo disso.

Não testado: npm, Codex, navegador, e as regras de licença, abandono e avisos do GitHub no verificador.
Modelo da configuração: [spike-orca-settings.json](spike-orca-settings.json).
