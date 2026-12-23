"""Dump the FastAPI OpenAPI schema for the typed frontend client.

Run via ``npm run generate:api`` in ``frontend/``; the JSON is an
intermediate artifact (gitignored) and the generated TypeScript is
committed like a lockfile — reviewed, reproducible, and regenerated
whenever the API surface changes.
"""

import json
from pathlib import Path

from mailguardian.main import create_app

out = Path(__file__).resolve().parents[1] / "openapi.json"
out.write_text(json.dumps(create_app().openapi(), indent=2))
print(f"Wrote {out}")
