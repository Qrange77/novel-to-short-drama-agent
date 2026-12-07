"""Compatibility import for novel_to_drama.api."""

import sys

from novel_to_drama import api

sys.modules[__name__] = api
