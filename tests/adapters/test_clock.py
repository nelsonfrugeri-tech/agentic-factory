from datetime import UTC

from factory.adapters import SystemClock


def test_now_is_utc_and_monotonic_never_goes_back() -> None:
    clock = SystemClock()
    first = clock.monotonic_ms()
    clock.sleep(0.01)
    assert clock.now().tzinfo is UTC
    assert clock.monotonic_ms() >= first + 10
    clock.sleep(-1)  # não levanta
