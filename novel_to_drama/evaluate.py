"""Compatibility import for backend.evaluate."""
import sys
from backend import evaluate

sys.modules[__name__] = evaluate
