"""Compatibility import for backend.book."""
import sys
from backend import book

sys.modules[__name__] = book
