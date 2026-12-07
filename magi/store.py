"""Compatibility import for novel_to_drama.store."""

import sys

from novel_to_drama import store

sys.modules[__name__] = store
