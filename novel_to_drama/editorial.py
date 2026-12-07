"""Compatibility import for backend.editorial."""
import sys
from backend import editorial

sys.modules[__name__] = editorial
