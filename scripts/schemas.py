"""Rebuild editor schemas from the same Pydantic models used by the CLI."""

import json
from pathlib import Path

from voicekit.suite import Case, Config

folder = Path(__file__).resolve().parents[1] / "schemas"
folder.mkdir(exist_ok=True)
for filename, model in (("scenario", Case), ("voicekit", Config)):
    schema = model.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    if model is Case:
        schema["oneOf"] = [
            {
                "required": ["caller"],
                "properties": {
                    "caller": {"type": "array"},
                    "behavior": {"type": "null"},
                    "first_message": {"type": "null"},
                    "expectations": {"maxItems": 0},
                },
            },
            {
                "required": ["behavior", "expectations"],
                "properties": {
                    "behavior": {"type": "string"},
                    "expectations": {"minItems": 1},
                    "caller": {"type": "null"},
                },
            },
        ]
    (folder / f"{filename}-v1.schema.json").write_text(
        json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
