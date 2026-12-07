"""Compatibility import for backend.render."""
import sys
from backend import render

sys.modules[__name__] = render
