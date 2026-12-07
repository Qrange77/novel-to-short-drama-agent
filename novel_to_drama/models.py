"""Compatibility import for backend.models."""
import sys
from backend import models

sys.modules[__name__] = models
