"""Configure Agno and uvicorn log levels from LOG_LEVEL env var.

Defaults to INFO. Set LOG_LEVEL=ERROR in production/Railway to stay
under the 500 logs/sec rate limit.

Import this module early in app/main.py to take effect before agents load.
"""

import logging
from os import getenv

from agno.utils.log import (
    set_log_level_to_debug,
    set_log_level_to_error,
    set_log_level_to_info,
    set_log_level_to_warning,
)

_LEVEL = getenv("LOG_LEVEL", "INFO").upper()

for _source in (None, "team", "workflow"):
    if _LEVEL == "DEBUG":
        set_log_level_to_debug(source_type=_source)
    elif _LEVEL in ("WARNING", "WARN"):
        set_log_level_to_warning(source_type=_source)
    elif _LEVEL == "ERROR":
        set_log_level_to_error(source_type=_source)
    else:
        set_log_level_to_info(source_type=_source)

# Also cap uvicorn / httpx / httpcore loggers
_py_level = getattr(logging, _LEVEL if _LEVEL != "WARN" else "WARNING", logging.INFO)
for _name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "httpcore"):
    logging.getLogger(_name).setLevel(_py_level)
