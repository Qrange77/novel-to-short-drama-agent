"""Compatibility import for backend.generate."""
import sys
from backend import generate

sys.modules[__name__] = generate
