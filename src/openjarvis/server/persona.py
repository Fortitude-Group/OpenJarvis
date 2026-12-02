"""The one persona file Jarvis speaks from (SOUL.md).

The HUD, the act runner and the morning digest all read it, so editing one file
changes all three. ``seed_soul()`` installs the tracked default without ever
overwriting a file the user has edited.

    python -c "from openjarvis.server.persona import seed_soul; print(seed_soul())"
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Optional, Tuple

log = logging.getLogger(__name__)

FALLBACK = (
    "You are Jarvis, a loyal, dry-witted British assistant. "
    "Keep replies short and spoken, and say \"sir\" sparingly."
)

# The stock stubs older installs wrote (cli/_bootstrap.py and cli/init_cmd.py),
# with LF line endings and with the CRLF a Windows editor leaves behind.
_STOCK_STUB = "# Agent Persona\n\nYou are Jarvis, a helpful personal AI assistant.\n"
STOCK_STUB_SHA256 = frozenset(
    hashlib.sha256(text.encode("utf-8")).hexdigest()
    for text in (_STOCK_STUB, _STOCK_STUB.replace("\n", "\r\n"))
)

SEED_PATH = Path(__file__).resolve().parents[3] / "configs" / "openjarvis" / "SOUL.md"

_warned = False


def soul_path() -> Path:
    """Where SOUL.md lives: the config's ``memory_files.soul_path``."""
    try:
        from openjarvis.core.config import load_config

        configured = load_config().memory_files.soul_path
        if configured:
            return Path(configured).expanduser()
    except Exception as exc:  # a broken config must not silence the persona
        log.debug("could not read soul_path from config: %s", exc)
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "SOUL.md"


def _warn_once(path: Path, why: str) -> None:
    global _warned
    if not _warned:
        _warned = True
        log.warning("Persona file %s is %s; using the built-in persona.", path, why)


def load_persona() -> Tuple[str, str, Path]:
    """Return ``(text, source, path)``; ``source`` is ``soul`` or ``fallback``.

    Reads the file on every call so an edit applies on the next request.
    """
    path = soul_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        _warn_once(path, "missing")
        return FALLBACK, "fallback", path
    except (OSError, UnicodeDecodeError) as exc:
        _warn_once(path, f"unreadable ({type(exc).__name__})")
        return FALLBACK, "fallback", path
    if not text.strip():
        _warn_once(path, "empty")
        return FALLBACK, "fallback", path
    return text, "soul", path


def seed_soul(
    seed: Optional[Path] = None, target: Optional[Path] = None
) -> str:
    """Install the tracked persona at ``target``.

    Copies only when the target is missing or is still a stock stub, so a
    personalised file is never overwritten. Returns ``"seeded"``, ``"kept"``
    or ``"missing-seed"``.
    """
    seed = Path(seed) if seed is not None else SEED_PATH
    target = Path(target) if target is not None else soul_path()
    if not seed.is_file():
        return "missing-seed"
    if target.exists():
        try:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError:
            return "kept"
        if digest not in STOCK_STUB_SHA256:
            return "kept"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(seed.read_bytes())
    return "seeded"
