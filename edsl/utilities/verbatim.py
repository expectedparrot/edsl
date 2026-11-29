"""Keep explicitly quoted text out of subsequent Jinja rendering passes."""

import re
from uuid import uuid4

from jinja2 import Undefined, pass_context


# A context-only key, inaccessible as a Jinja variable name. It never enters
# the serialized Survey, Scenario, or Results.
CONTEXT_KEY = "edsl verbatim output fragments"
_TOKEN = re.compile(r"\ue000EDSL_QUOTE_[0-9a-f]{32}\ue001")


class VerbatimFragments(dict):
    def protect(self, text):
        token = f"\ue000EDSL_QUOTE_{uuid4().hex}\ue001"
        self[token] = text
        return token

    def restore(self, text):
        if not self:
            return text
        return _TOKEN.sub(lambda match: self.get(match[0], match[0]), text)


@pass_context
def verbatim(context, value):
    """Emit the value as text after authored template expansion finishes."""
    if isinstance(value, Undefined):
        return value
    store = context.get(CONTEXT_KEY)
    if not isinstance(store, VerbatimFragments):
        # One-pass renderers already treat emitted text literally.
        return str(value)
    return store.protect(str(value))
