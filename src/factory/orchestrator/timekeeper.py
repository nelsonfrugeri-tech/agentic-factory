"""Reparte o tempo do run em trechos que não se sobrepõem e percebe quando o Mac dormiu."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from factory.contracts import RunState, StepStatus, TimeKind, TimeSegment
from factory.orchestrator.decide import time_kind
from factory.orchestrator.session import Session

SLEEP_GAP_S: Final = 5.0  # diferença entre os relógios que só um Mac dormindo explica
WAIT_GAP_S: Final = 30.0  # uma espera que durou isto a mais do que o pedido


class Timekeeper:
    def __init__(self, session: Session) -> None:
        self.s = session
        run = session.run
        segments = session.registry.time_segments(run.run_id)
        self._last = max((item.ended_at for item in segments), default=run.created_at)
        self._mono = session.ports.clock.monotonic_ms()
        self._cover_absence()

    def _cover_absence(self) -> None:
        """O tempo em que não havia executor. Os agentes abertos no Orca continuaram trabalhando."""
        run = self.s.run
        working = run.state not in (RunState.PAUSED, RunState.WAITING_PERSON, RunState.DRAFT) and any(
            step.role is not None and step.status is StepStatus.RUNNING
            for step in self.s.registry.steps(run.run_id, run.round_no)
        )
        self._add(time_kind(run.state, working), self.s.ports.clock.now())

    def tick(self, kind: TimeKind) -> None:
        """Fecha o trecho que começou no último registro."""
        clock = self.s.ports.clock
        now, mono = clock.now(), clock.monotonic_ms()
        awake = self._last + timedelta(milliseconds=mono - self._mono)
        self._mono = mono
        if (now - awake).total_seconds() > SLEEP_GAP_S:
            self._add(kind, awake)
            kind = TimeKind.ASLEEP
        self._add(kind, now)

    def wait(self, seconds: float, kind: TimeKind) -> None:
        clock = self.s.ports.clock
        self.tick(kind)
        before = clock.now()
        clock.sleep(seconds)
        expected = before + timedelta(seconds=seconds)
        if (clock.now() - expected).total_seconds() > WAIT_GAP_S:
            self._add(kind, expected)  # o relógio monotônico pode não parar; a espera longa demais denuncia o sono
            self._add(TimeKind.ASLEEP, clock.now())
            self._mono = clock.monotonic_ms()
        else:
            self.tick(kind)

    def _add(self, kind: TimeKind, until: datetime) -> None:
        if until <= self._last:
            return
        self.s.registry.add_segment(self.s.lease, TimeSegment(self.s.lease.run_id, kind, self._last, until))
        self._last = until
