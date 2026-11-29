"""The web server:  uv run uvicorn app.main:app --reload --port 8000"""

import logging

from dotenv import load_dotenv

from app.bootstrap import build
from app.channels.slack import mount_slack
from app.channels.web import create_app
from app.config import load_settings

load_dotenv()
settings = load_settings()
wired = build(settings)
app = create_app(wired.runner, wired.conversations, wired.booking, settings)
slack_enabled = mount_slack(app, wired.runner, wired.conversations, wired.booking, settings)
# uvicorn prints this logger's INFO lines; the app's own loggers are not set up to print INFO.
logging.getLogger("uvicorn.error").info(
    "Slack channel %s", "enabled at POST /slack/events" if slack_enabled else "disabled (SLACK_BOT_TOKEN or SLACK_SIGNING_SECRET not set)"
)
