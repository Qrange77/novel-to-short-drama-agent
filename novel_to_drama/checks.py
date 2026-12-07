"""Compatibility import for backend.checks."""
import sys
from backend import checks

sys.modules[__name__] = checks
