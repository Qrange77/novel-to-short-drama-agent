"""ASGI entry point for local development and deployment."""
from backend.api import create_app

app = create_app()
