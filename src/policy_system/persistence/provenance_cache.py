"""Keeps the active-provenance snapshot between page renders.

Every HTML page shows the provenance counts, and the full snapshot is every active
parameter with its source quote: about 3.2 MB from the database for each render. The
snapshot only changes when parameter or chapter rows change, so it is reused until a small
fingerprint query says they did. The fingerprint returns a few hundred bytes.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable

# Row counts, newest and latest-closed recorded times, and a checksum of each parameter's figure
# and quote hash. A new version, a closed version, a delete or an in-place edit changes it.
PROVENANCE_FINGERPRINT_SQL = """
SELECT
    (SELECT count(*) FROM parameters) AS parameter_rows,
    (SELECT max(lower(recorded_period)) FROM parameters) AS parameter_newest,
    (SELECT max(upper(recorded_period)) FROM parameters WHERE NOT upper_inf(recorded_period))
        AS parameter_last_closed,
    (SELECT coalesce(sum(hashtextextended(
        param_id::text || ':' || value_int::text || ':' || coalesce(quote_sha256, ''), 0
    )::numeric), 0) FROM parameters) AS parameter_checksum,
    (SELECT count(*) FROM policy_chapters) AS chapter_rows,
    (SELECT max(lower(recorded_period)) FROM policy_chapters) AS chapter_newest,
    (SELECT max(upper(recorded_period)) FROM policy_chapters WHERE NOT upper_inf(recorded_period))
        AS chapter_last_closed;
"""


class FingerprintedCache[T]:
    """A few most-recent values, each valid while its fingerprint is unchanged and not too old."""

    def __init__(
        self,
        capacity: int = 4,
        max_age_seconds: float = 24 * 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capacity = capacity
        self._max_age = max_age_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, tuple[Hashable, float, T]] = OrderedDict()

    def get(self, key: Hashable, fingerprint: Hashable) -> T | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            stored_fingerprint, stored_at, value = entry
            if stored_fingerprint != fingerprint or self._clock() - stored_at > self._max_age:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return value

    def put(self, key: Hashable, fingerprint: Hashable, value: T) -> None:
        with self._lock:
            self._entries[key] = (fingerprint, self._clock(), value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
