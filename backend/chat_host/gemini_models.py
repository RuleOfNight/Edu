"""Take turns between Gemini models. Each has its own free quota per minute and per day."""
from __future__ import annotations

import asyncio, logging, re, time

import httpx

from backend.config import LLM_FALLBACK_MODELS

log = logging.getLogger(__name__)
PATIENCE = 20    # Longest wait for a model to come back, in seconds.
DEADLINE = 75    # No new attempt for one step after this.
_resting: dict[tuple[int, str], float] = {}   # (key, model) -> when it can be asked again.
_failures: dict[tuple[int, str], int] = {}


def order(first, spare=False):
    """The chosen model, then the others. Spare work leaves the chosen model for last."""
    names = list(dict.fromkeys([first, *LLM_FALLBACK_MODELS]))
    return names[1:] + names[:1] if spare else names


def pick(api_key, names):
    """The first model that is ready, or the one that will be soonest, and the wait for it."""
    now = time.monotonic()
    waits = [max(0.0, _resting.get((hash(api_key), name), 0) - now) for name in names]
    best = min(range(len(names)), key=lambda i: (waits[i], i))
    return names[best], waits[best]


def worked(api_key, name):
    _resting.pop((hash(api_key), name), None)
    _failures.pop((hash(api_key), name), None)


def rest(api_key, name, code, details=''):
    """Set a model aside after a failure another model may not have. False means every model would fail."""
    slot = hash(api_key), name
    text = str(details)
    if code == 429:
        delay = re.search(r"retryDelay\W+(\d+)", text)
        seconds = 3600 if 'PerDay' in text else int(delay[1]) + 1 if delay else 60
    elif code == 404:   # Retired, or closed to this key.
        seconds = 3600
    elif code is None or code >= 500:   # Busy, or no reply in time.
        _failures[slot] = _failures.get(slot, 0) + 1
        seconds = min(60, 2 ** (_failures[slot] + 1))
    else:
        return False
    _resting[slot] = time.monotonic() + seconds
    log.warning('Gemini model %s set aside for %s s: %s', name, seconds, code or 'no reply')
    return True


async def generate(client, api_key, first, **request):
    """One reply from the first model that can give it. Any of them can continue the same conversation."""
    from google.genai import errors
    names, started, failure = order(first), time.monotonic(), None
    while True:
        name, wait = pick(api_key, names)
        if failure and (wait > PATIENCE or time.monotonic() - started + wait > DEADLINE):
            raise failure
        await asyncio.sleep(min(wait, PATIENCE))
        try:
            reply = await asyncio.to_thread(client.models.generate_content, model=name, **request)
        except errors.APIError as exc:
            if not rest(api_key, name, exc.code, exc.details):
                raise
            failure = exc
        except httpx.TransportError as exc:
            rest(api_key, name, None)
            failure = exc
        else:
            worked(api_key, name)
            return reply
