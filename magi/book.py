"""Compatibility import for novel_to_drama.book."""

import sys

from novel_to_drama import book

sys.modules[__name__] = book
