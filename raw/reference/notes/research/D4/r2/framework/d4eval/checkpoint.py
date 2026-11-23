"""Publish a complete JSON checkpoint without overwriting the old file in place.

Retries address transient Windows access/sharing/lock errors, not sampler work.
The external supervisor's existing deadline also covers these bounded waits.
Atomic replacement concerns visibility of the file; this is not a guarantee of
durability across a power failure, nor a workaround for permanent permissions.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time


RETRY_DELAYS_SECONDS = (0.01, 0.02, 0.04, 0.08, 0.16)
RETRYABLE_WINDOWS_ERRORS = frozenset((5, 32, 33))


def write_checkpoint(result_path, result):
    """Write once, then attempt at most six atomic replacements.

    Only ``winerror`` 5 (access denied), 32 (sharing violation), or 33 (lock
    violation) is retryable. Access denied may be permanent: exhaustion remains
    an error. Other errors propagate immediately. The previous checkpoint is
    never unlinked or opened for writing, and there is no direct-write fallback.

    A unique temporary file in the destination directory is fully written and
    closed before replacement. On failure it is retained for diagnosis (possibly
    incomplete if writing itself failed); it is never treated as a result by the
    supervisor. On success os.replace consumes it. The original exception is
    re-raised with a diagnostic note; retry/recovery messages go to stderr even
    when replacement eventually succeeds. No input object is mutated.
    """
    destination = Path(result_path)
    # Serialize before creating a file: encoding failures cannot damage either
    # the authoritative checkpoint or leave a partially serialized replacement.
    encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, name = tempfile.mkstemp(prefix=destination.name + ".", suffix=".tmp",
                                dir=destination.parent)
    temporary = Path(name)
    attempts = 0
    waited = 0.0
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
        for attempt in range(1, len(RETRY_DELAYS_SECONDS) + 2):
            attempts = attempt
            try:
                os.replace(temporary, destination)
            except OSError as exc:
                if (getattr(exc, "winerror", None) not in RETRYABLE_WINDOWS_ERRORS
                        or attempt > len(RETRY_DELAYS_SECONDS)):
                    raise
                delay = RETRY_DELAYS_SECONDS[attempt - 1]
                print(f"checkpoint replace retry {attempt}/{len(RETRY_DELAYS_SECONDS)}: "
                      f"winerror={exc.winerror}; sleep={delay:.2f}s; "
                      f"destination={destination}", file=sys.stderr, flush=True)
                time.sleep(delay)
                waited += delay
            else:
                if attempt > 1:
                    print(f"checkpoint replace recovered after {attempt} attempts: "
                          f"destination={destination}", file=sys.stderr, flush=True)
                return {"attempts": attempt, "retries": attempt - 1,
                        "retry_sleep_seconds": waited}
    except BaseException as exc:
        note = (f"Checkpoint publication failed after {attempts} replace attempts; "
                f"previous destination was not deleted or written in place: {destination}. "
                f"Diagnostic temporary file retained: {temporary}")
        exc.add_note(note)
        print(note, file=sys.stderr, flush=True)
        raise
