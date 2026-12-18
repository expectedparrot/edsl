"""Task-local observation of actual EDSL provider calls, including retries.

Observers receive prompts/provider results, never transport credentials. Cached
answers do not invoke this boundary. An unset observer preserves normal execution.
"""

from contextlib import contextmanager
from contextvars import ContextVar

_observer = ContextVar("edsl_model_call_observer", default=None)


@contextmanager
def observe_model_calls(observer):
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


async def execute_with_observer(model, call, params, question_name=None):
    observer = _observer.get()
    if observer is None:
        return await call(**params)
    return await observer(model, call, params, question_name)
