"""Compatibility import for backend.demo."""
import sys
from backend import demo

sys.modules[__name__] = demo
