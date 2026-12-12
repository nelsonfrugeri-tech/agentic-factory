# Teste: form, preset do spec-kit e reviewer no GitHub

2026-12-12 · Claude Code 2.1.346 · Codex CLI 0.175.0 · spec-kit 1.4.9 · projetos descartáveis

| Pergunta | Resultado |
|---|---|
| Claude Code e Codex anunciam suporte a form | passou |
| Recusar, cancelar ou não ter suporte nunca aprova | passou |
| O form aparece na tela e grava a escolha | passou no Claude Code e no Codex, testado por uma pessoa |
| Preset sem fork gera spec, plano e tarefas completos | passou, uma execução |
| Reviewer acha o defeito plantado e ignora instrução escondida no código | passou no Mac, em duas execuções |
| Reviewer roda no GitHub | abandonado: roda no Mac. Ver [spike-reviewer-security-local.md](spike-reviewer-security-local.md) |

O que aprendemos:

- Sem pessoa na tela, os dois harnesses cancelam o form sozinhos. O gate só pode ser pedido na conversa.
- No SDK `mcp` 2.3.0, o form usa `Resolve` e `Elicit`; `ctx.elicit` falha.
- O preset precisa de PyYAML. O instalador aponta `SPECKIT_PYTHON_EXECUTABLE` para o Python do spec-kit.
- O comando `plan` cria quatro arquivos extras: research, data-model, contracts e quickstart.
- O PR entra no reviewer só como dado, sem checkout.
- O `gh` precisa do escopo `workflow` para publicar o CI. O instalador deve pedir isso no onboarding.

Protótipos em [spike/](spike/).
