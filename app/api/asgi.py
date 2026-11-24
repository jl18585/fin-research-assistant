"""`uvicorn app.api.asgi:app` - the application built from the environment."""

from app.api.main import create_app

app = create_app()
