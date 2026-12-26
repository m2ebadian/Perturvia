"""Keep run tokens out of the gateway's logs."""

import logging
import re
from copy import deepcopy
from typing import Any

from uvicorn.config import LOGGING_CONFIG
from uvicorn.logging import AccessFormatter, DefaultFormatter

# The path segment after /mcp/, but not in file paths of the installed mcp package.
_AFTER_MCP = re.compile(r"(?<!site-packages)(/mcp/+)([^/\s?#\"']+)", re.IGNORECASE)
# Anything shaped like a run token (32 random bytes in URL-safe base64), in case
# someone gets the URL wrong.
_TOKEN_SHAPED = re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])", re.ASCII)


def mask_tokens(text: str) -> str:
    """Shorten every run token in the text to its first 4 characters."""
    text = _AFTER_MCP.sub(lambda match: f"{match[1]}{match[2][:4]}...", text)
    return _TOKEN_SHAPED.sub(lambda match: f"{match[0][:4]}...", text)


# Masking happens on the finished line, so it also covers arguments and tracebacks.
class MaskedFormatter(DefaultFormatter):
    def format(self, record: logging.LogRecord) -> str:
        return mask_tokens(super().format(record))


class MaskedAccessFormatter(AccessFormatter):
    def format(self, record: logging.LogRecord) -> str:
        return mask_tokens(super().format(record))


def log_config() -> dict[str, Any]:
    """Uvicorn's log config with masking, also used for all other loggers."""
    config = deepcopy(LOGGING_CONFIG)
    config["formatters"]["default"]["()"] = MaskedFormatter
    config["formatters"]["access"]["()"] = MaskedAccessFormatter
    config["root"] = {"handlers": ["default"], "level": "WARNING"}
    # main.py logs which runs ended. Its logger is "__main__" when run as a script.
    for name in ("main", "__main__"):
        config["loggers"][name] = {"level": "INFO"}
    return config
