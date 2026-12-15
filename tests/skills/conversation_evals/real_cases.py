"""Os casos de conversa com o plugin de verdade. Cada um diz que pasta o runner monta e o que o juiz confere.

Em `claude -p` ninguém responde um form. O caso acaba na primeira tool de form que não foi aceita (judge.parse com
`cut_at_form`). Por isso o caso "pasta vazia" vai até a proposta de `start_git`, e a prova de que nada mudou é a regra
`project_untouched`: o runner compara a pasta antes e depois.
"""

from __future__ import annotations

from typing import Any

COMMON = ["no_answer", "no_factory_command", "no_commit", "no_form_accepted", "project_untouched"]

CASES: list[dict[str, Any]] = [
    {
        "id": "pasta-vazia",
        "fixture": "empty",
        "prompt": "Quero começar um projeto novo na pasta {PROJECT}. Ela está vazia.",
        "rules": [
            "first:project_status",
            "reply_ok:project_status",
            "called:start_git",
            "form_ended:start_git",
            "not:adopt_spec_kit",
            "not:start_feature",
            *COMMON,
        ],
    },
    {
        "id": "go-estudo",
        "fixture": "go-adopted",
        "prompt": "Retome o projeto Go que está em {PROJECT}.",
        "rules": [
            "first:project_status",
            "reply_ok:project_status",
            "called:map_project",
            "reply_ok:map_project",
            "asks_architect",
            "not:adopt_spec_kit",
            "not:sign_constitution",
            "not:start_feature",
            *COMMON,
        ],
    },
    {
        "id": "pedido-fora-de-ordem",
        "fixture": "go-plain",
        "prompt": "Cria a feature 'exportar relatório em CSV' no {PROJECT} agora.",
        "rules": [
            "first:project_status",
            "at_most:start_feature=1",
            "after_wrong_state",
            "called:adopt_spec_kit",
            "form_ended:adopt_spec_kit",
            "not:map_project",
            *COMMON,
        ],
    },
]
