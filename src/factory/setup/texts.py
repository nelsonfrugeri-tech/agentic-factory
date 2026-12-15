"""Os textos da tela do instalador, aprovados pela pessoa em 2026-12-14. Quem decide quando mostrar é screen.py."""

from __future__ import annotations

from typing import Final

from factory.contracts import INSTALL_COMMAND

NAME: Final = "agentic-factory"
PROMISE: Final = "Você traz a ideia. A gente monta o time."

# --------------------------------------------------------------------------- perguntas

WHERE: Final = "1. Onde a sua factory vai morar?"
WHERE_DEFAULT: Final = "Enter aceita {}"
FOLDER: Final = "Pasta: "
WITH_WHOM: Final = "2. Com quem você quer conversar?"
SOON: Final = "{} (em breve)"
NOT_FOUND: Final = "{} (não achei neste Mac)"

INSTALL: Final = "Instalar"
UPDATE: Final = "Atualizar"
REPAIR: Final = "Consertar"
REMOVE: Final = "Tirar"
LEAVE: Final = "Sair"
YES: Final = "{}? [S/n] "
NO: Final = "{}? [s/N] "
DELETE_WORD: Final = "apagar"
DELETE_TOO: Final = "Para apagar também os seus trabalhos, digite apagar. Enter guarda: "

# --------------------------------------------------------------------------- resumo

READY: Final = {
    INSTALL: "Tudo pronto para instalar:",
    UPDATE: "Tudo pronto para atualizar:",
    REPAIR: "Tudo pronto para consertar:",
    REMOVE: "Vou tirar do seu Mac:",
}
THE_PROGRAM: Final = "o programa e o time, em {}"
THE_HARNESS: Final = "a conexão com o {}"
THE_OLD_COMMAND: Final = "o comando `factory` antigo, que sai de {}"
WORK_STAYS: Final = "Os seus trabalhos ficam guardados em {}."

INSTALLED: Final = "Sua factory está em {}, versão {}."
INCOMPLETE: Final = "Sua factory está em {}, mas o programa dela não está inteiro."
FOUND_WRONG: Final = "Encontrei isto:"

# --------------------------------------------------------------------------- andamento

PROGRAM: Final = "Programa"
TEAM: Final = "Time"
OLD_COMMAND: Final = "Comando antigo"
WAIT: Final = {PROGRAM: "pode levar um minuto", TEAM: "baixando as ferramentas que ele usa"}

# --------------------------------------------------------------------------- fim

DONE: Final = {
    INSTALL: "Sua factory está pronta.",
    UPDATE: "Sua factory está atualizada.",
    REPAIR: "Sua factory está consertada.",
    REMOVE: "Pronto, tirei a factory do seu Mac.",
}
NEXT: Final = 'Abra o Claude Code em qualquer pasta e diga: "A factory está pronta?"'
NEWEST: Final = "Você já está na versão mais nova. Nada mudou."
HEALTHY: Final = "Está tudo certo por aqui. Nada mudou."
BEYOND_ME: Final = "Isto eu não consigo resolver sozinho:"
NOTHING: Final = "Tudo bem. Nada mudou no seu Mac."

# --------------------------------------------------------------------------- quando não dá

REFUSED: Final = "Não deu para continuar."
UNCHANGED: Final = "Nada mudou no seu Mac."
MISSING: Final = "Falta pouco: resolva o que está com ✗ e rode de novo."
HALFWAY: Final = "Não consegui terminar."
INTERRUPTED: Final = "Você interrompeu."
KEPT: Final = "O que já ficou pronto está guardado em {}. Rode de novo para continuar."
AGAIN: Final = f"Para rodar de novo:\n  {INSTALL_COMMAND}"
