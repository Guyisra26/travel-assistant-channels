"""The web server:  uv run uvicorn app.main:app --reload --port 8000"""

from dotenv import load_dotenv

from app.bootstrap import build
from app.channels.web import create_app
from app.config import load_settings

load_dotenv()
settings = load_settings()
app = create_app(*build(settings), settings)
