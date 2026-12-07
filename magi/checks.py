"""Compatibility import for novel_to_drama.checks."""

import sys

from novel_to_drama import checks

sys.modules[__name__] = checks
