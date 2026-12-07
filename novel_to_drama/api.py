"""Compatibility import for backend.api."""
import sys
from backend import api

sys.modules[__name__] = api
