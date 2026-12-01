import os

from pydantic_ai import models

# No test may call a real model. A real request now raises instead of costing money.
models.ALLOW_MODEL_REQUESTS = False
# No test may spend the SerpApi quota: a key in the shell that runs the tests is dropped.
os.environ.pop("SERPAPI_API_KEY", None)
