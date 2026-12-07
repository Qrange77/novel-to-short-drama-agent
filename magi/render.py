"""Compatibility import for novel_to_drama.render."""

import sys

from novel_to_drama import render

sys.modules[__name__] = render
