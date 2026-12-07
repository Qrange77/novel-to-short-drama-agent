"""Compatibility import for novel_to_drama.harness."""

import sys

from novel_to_drama import harness

sys.modules[__name__] = harness
