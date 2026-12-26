"""Shows that a hostile text is read fast, on a machine of any speed."""

import time

SIZE = 512_000
# CPU time, not time on the clock. The slowest text takes 1 to 2 seconds, depending on the machine.
_MOST_SECONDS = 8


def _seconds(call, size):
    started = time.process_time()
    call(size)
    return time.process_time() - started


def read_fast(call, size=SIZE):
    """Fails if the time of call(size) grows much faster than size, or if it is far too long.

    Four times the size may take eight times as long; quadratic time would take sixteen times as long. A busy
    machine can disturb a measurement, so the best of three counts. The 0.2 seconds cover times too short to
    compare.
    """
    measured = []
    for _ in range(3):
        quarter, full = _seconds(call, size // 4), _seconds(call, size)
        if full < min(8 * quarter + 0.2, _MOST_SECONDS):
            return
        measured.append((quarter, full))
    raise AssertionError(f"seconds for a quarter of the size and for all of it: {measured}")
