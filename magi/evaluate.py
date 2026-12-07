"""Compatibility import for novel_to_drama.evaluate."""

import sys

from novel_to_drama import evaluate

sys.modules[__name__] = evaluate
