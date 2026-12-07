"""Compatibility import for backend.review."""
import sys
from backend import review

sys.modules[__name__] = review
