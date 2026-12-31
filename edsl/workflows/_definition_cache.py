"""Bounded reuse of compiled definitions keyed by exact serialized text."""

from collections import OrderedDict, namedtuple
from functools import wraps
from threading import RLock

CacheInfo = namedtuple("CacheInfo", "hits misses maxsize currsize maxbytes currbytes")


def definition_cache(*, maxsize, maxbytes):
    """Limit both retained entries and their combined UTF-8 key bytes.

    Compilation runs outside the lock, as with functools.lru_cache. Concurrent
    misses may compile twice. Callers must detach returned mutable definitions;
    this helper must never receive coordinators, connections, or live run state.
    The byte budget covers serialized keys, not total Python object memory.
    """
    if (
        type(maxsize) is not int
        or type(maxbytes) is not int
        or min(maxsize, maxbytes) <= 0
    ):
        raise ValueError("Definition cache bounds must be positive integers")

    def decorate(compile_definition):
        cache = OrderedDict()
        lock = RLock()
        hits = misses = retained_bytes = generation = 0

        @wraps(compile_definition)
        def load(*parts):
            nonlocal hits, misses, retained_bytes
            if any(not isinstance(part, str) for part in parts):
                raise TypeError("Definition cache keys must be serialized strings")
            with lock:
                if parts in cache:
                    hits += 1
                    cache.move_to_end(parts)
                    return cache[parts][0]
                misses += 1
                started_generation = generation
            weight = sum(len(part.encode("utf-8")) for part in parts)
            result = compile_definition(*parts)
            if weight > maxbytes:
                return result
            with lock:
                # A clear issued while compilation was running remains effective.
                if generation != started_generation:
                    return result
                if parts in cache:
                    cache.move_to_end(parts)
                    return cache[parts][0]
                while cache and (
                    len(cache) >= maxsize or retained_bytes + weight > maxbytes
                ):
                    _, (_, removed_bytes) = cache.popitem(last=False)
                    retained_bytes -= removed_bytes
                cache[parts] = (result, weight)
                retained_bytes += weight
            return result

        def cache_clear():
            nonlocal hits, misses, retained_bytes, generation
            with lock:
                cache.clear()
                hits = misses = retained_bytes = 0
                generation += 1

        def cache_info():
            with lock:
                return CacheInfo(
                    hits, misses, maxsize, len(cache), maxbytes, retained_bytes
                )

        load.cache_clear = cache_clear
        load.cache_info = cache_info
        return load

    return decorate
