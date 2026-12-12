"""Terminal do modo headless: JSON inteiro no arquivo, texto legível e sem controles na tela."""

import json
import subprocess
import sys
from pathlib import Path

from factory.adapters.orca import STREAM_VIEW


def test_keeps_every_line_and_shows_a_safe_summary(tmp_path: Path) -> None:
    text = {"type": "text", "text": "olá\x1b]0;título\x07"}
    use = {"type": "tool_use", "name": "Read", "input": {"file_path": "/a"}}
    events = [
        {"type": "assistant", "message": {"content": [text, use]}},
        {"type": "result", "is_error": False},
    ]
    raw = "".join(json.dumps(event) + "\n" for event in events).encode() + b"n\xe3o \xe9 json\n"
    output = tmp_path / "logs/saida.jsonl"
    output.parent.mkdir()
    done = subprocess.run(
        [sys.executable, "-I", str(STREAM_VIEW), str(output)], input=raw, capture_output=True, check=True, timeout=10
    )
    assert output.read_bytes() == raw
    shown = done.stdout.decode()
    assert "olá" in shown
    assert "Read" in shown
    assert "\x1b" not in shown
    assert "\x07" not in shown
