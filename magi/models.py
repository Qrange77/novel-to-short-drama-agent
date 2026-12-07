"""Compatibility import for novel_to_drama.models."""

import sys

from novel_to_drama import models

sys.modules[__name__] = models
