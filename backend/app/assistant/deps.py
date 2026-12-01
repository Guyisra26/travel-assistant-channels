"""What every tool call gets from our code: who is asking, and the services it may use.

The model never sees this object. The agent hands it to each tool, so a tool can
search without knowing how the catalog was built.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.services.booking import Booking
from app.services.catalog import Catalog


@dataclass
class Deps:
    user_id: str
    channel: Literal["terminal", "web", "slack"]  # where the reply is shown, which decides how results are presented
    catalog: Catalog
    booking: Booking
    today: date
    searched: bool = False  # a search ran or is running in this turn; Deps is built per turn, so the search tools allow one per turn
