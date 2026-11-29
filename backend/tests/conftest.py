from pydantic_ai import models

# No test may call a real model. A real request now raises instead of costing money.
models.ALLOW_MODEL_REQUESTS = False
