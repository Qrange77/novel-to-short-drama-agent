"""Compatibility import for backend.store."""
import sys
from backend import store

sys.modules[__name__] = store
