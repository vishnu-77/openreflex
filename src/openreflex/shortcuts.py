"""Opt-in SDK for pure, authorised, state-versioned lookups.

The caller must provide a state version covering every dependency and perform
authorisation on every invocation. Never use this for writes or arbitrary tools.
"""
from collections import OrderedDict
from copy import deepcopy
from threading import RLock


class LookupReuse:
    def __init__(self, capacity: int = 64):
        if not 1 <= capacity <= 1024:
            raise ValueError("capacity out of range")
        self.capacity = capacity
        self._values = OrderedDict()
        self._lock = RLock()

    def clear(self):
        with self._lock:
            self._values.clear()

    def lookup(self, *, principal: str, operation: str, key: str, state_version: str,
               authorised, read, pure: bool = False):
        """Return (value, reused). State tokens and operation IDs are caller-owned.
        Each instance must be confined to one trust domain; no persistent cache.
        """
        if not authorised():
            raise PermissionError("lookup not authorised")
        if not pure or not all(isinstance(v, str) and v for v in
                               (principal, operation, key, state_version)):
            return read(), False
        cache_key = (principal, operation, key, state_version)
        with self._lock:
            if cache_key in self._values:
                self._values.move_to_end(cache_key)
                return deepcopy(self._values[cache_key]), True
            value = read()
            self._values[cache_key] = deepcopy(value)
            while len(self._values) > self.capacity:
                self._values.popitem(last=False)
            return value, False
