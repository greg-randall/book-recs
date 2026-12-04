import json
import re
from pathlib import Path


def saved_reply(error: str) -> str:
    """The text of the file an error says it saved the reply to."""
    return Path(re.search(r"saved to (.+?\.txt)", error).group(1)).read_text(encoding="utf-8")


def saved_json(error: str):
    return json.loads(saved_reply(error))
