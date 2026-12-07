"""Compatibility import for backend.harness."""
import sys
from backend import harness

sys.modules[__name__] = harness
