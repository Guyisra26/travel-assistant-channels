"""The web server:  uv run uvicorn app.main:app --reload --port 8000

If the web page was built (cd web && npm run build), this server serves it at /,
so the page and the API share one address and the identity cookie just works.
"""

import logging
from pathlib import Path

from dotenv import load_dotenv
from fastapi.staticfiles import StaticFiles

from app.bootstrap import build
from app.channels.slack import mount_slack
from app.channels.web import create_app
from app.config import load_settings

# The app's own INFO lines (each tool call, each refusal) go to the server log, next to uvicorn's request lines.
logging.getLogger("app").setLevel(logging.INFO)
logging.getLogger("app").addHandler(logging.StreamHandler())

load_dotenv()
settings = load_settings()
wired = build(settings)
app = create_app(wired.runner, wired.conversations, wired.booking, settings)
slack_enabled = mount_slack(app, wired.runner, wired.conversations, wired.booking, settings)
# uvicorn prints this logger's INFO lines; the app's own loggers are not set up to print INFO.
logging.getLogger("uvicorn.error").info(
    "Slack channel %s", "enabled at POST /slack/events" if slack_enabled else "disabled (SLACK_BOT_TOKEN or SLACK_SIGNING_SECRET not set)"
)

WEB_DIST = Path(__file__).parents[2] / "web" / "dist"
if WEB_DIST.is_dir():
    # Mounted last: every /api and /slack route above wins, anything else is a file of the page.
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
