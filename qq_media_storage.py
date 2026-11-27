"""Reclaim older Pokémon card uploads from the current QQ bot's material store."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from urllib.parse import quote, urlencode
from weakref import WeakKeyDictionary

log = logging.getLogger(__name__)
MATERIALS = '/v2/media-images'
MATERIAL_PREPARE = MATERIALS + '/prepare'
MATERIAL_COMPLETE = MATERIALS + '/complete'
QUOTA_ERROR = 40035007
CLEANUP_THRESHOLD = 90
CHECK_INTERVAL = 60
FORCED_CHECK_INTERVAL = 10
MINIMUM_AGE = 600
SWEEP_TIMEOUT = 12
REQUEST_TIMEOUT = 4
DELETE_BATCH_SIZE = 4
CARD_FILENAME = re.compile(r'pokemon-card-[0-9a-f]{12}\.(?:png|jpeg|gif|webp)')
IMAGE_ID = re.compile(r'[a-zA-Z0-9_-]{1,200}')
Request = Callable[..., Awaitable[object]]


def _integer(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,20}', value):
        return int(value)
    return None


def _error_code(exc: Exception) -> int | None:
    return _integer(getattr(exc, 'code', None))


class QQMediaStorage:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._active: Counter[str] = Counter()
        self._next_check = 0.0
        self._next_forced_check = 0.0

    async def upload_step(self, request: Request, path: str, payload: dict) -> object:
        """Retry prepare or complete once after reclaiming available slots."""
        async with self._lock:
            if path == MATERIAL_PREPARE:
                await self._sweep(request, force=False)
            try:
                response = await request('POST', path, payload)
            except Exception as exc:
                if _error_code(exc) != QUOTA_ERROR or not await self._sweep(request, force=True):
                    raise
                response = await request('POST', path, payload)
            if path == MATERIAL_COMPLETE and isinstance(response, Mapping) and response.get('image_id'):
                self._active[str(response['image_id'])] += 1
            return response

    async def release(self, request: Request, image_id: str) -> None:
        """Delete a completed upload after the final in-flight reply releases it."""
        async with self._lock:
            if self._active[image_id] > 1:
                self._active[image_id] -= 1
                return
            self._active.pop(image_id, None)
            await self._delete(request, image_id, REQUEST_TIMEOUT)

    async def _delete(self, request: Request, image_id: str, timeout: float) -> bool:
        path = f'{MATERIALS}/{quote(image_id, safe="")}/delete'
        try:
            await asyncio.wait_for(request('DELETE', path), timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - deletion is best effort for all SDKs
            code = _error_code(exc)
            if code in (40035008, 40035009):
                return True
            log.warning('QQ card material cleanup failed (%s, code %s)', type(exc).__name__, code)
            return False
        return True

    def _eligible(self, entry: object, cutoff: float) -> tuple[int, str] | None:
        if not isinstance(entry, Mapping):
            return None
        name, image_id = entry.get('file_name'), entry.get('image_id')
        if not isinstance(name, str) or not CARD_FILENAME.fullmatch(name):
            return None
        if not isinstance(image_id, str) or not IMAGE_ID.fullmatch(image_id) or image_id in self._active:
            return None
        created_at = _integer(entry.get('created_at'))
        if created_at is None or not 0 < created_at <= cutoff:
            return None
        return created_at, image_id

    async def _candidates(self, request: Request, *, force: bool, deadline: float) -> list[str]:
        candidates: dict[str, int] = {}
        cursor = ''
        visited = set()
        cutoff = time.time() - MINIMUM_AGE
        while cursor not in visited and (remaining := deadline - time.monotonic()) > 0:
            visited.add(cursor)
            path = MATERIALS + ('?' + urlencode({'cursor': cursor}) if cursor else '')
            try:
                page = await asyncio.wait_for(request('GET', path), timeout=min(remaining, REQUEST_TIMEOUT))
            except Exception as exc:  # noqa: BLE001 - listing failures leave delivery available
                log.warning('QQ material listing unavailable (%s, code %s)', type(exc).__name__, _error_code(exc))
                break
            if not isinstance(page, Mapping) or not isinstance(images := page.get('images'), list):
                break
            if not cursor and not force:
                total = _integer(page.get('total'))
                if total is None or total < CLEANUP_THRESHOLD:
                    break
            for entry in images:
                candidate = self._eligible(entry, cutoff)
                if candidate is not None:
                    created_at, image_id = candidate
                    candidates[image_id] = created_at
            cursor = page.get('next_cursor')
            if not isinstance(cursor, str) or not cursor:
                break
        return sorted(candidates, key=candidates.__getitem__)

    async def _sweep(self, request: Request, *, force: bool) -> int:
        now = time.monotonic()
        if force:
            if now < self._next_forced_check:
                return 0
            self._next_forced_check = now + FORCED_CHECK_INTERVAL
        elif now < self._next_check:
            return 0
        self._next_check = now + CHECK_INTERVAL
        deadline = now + SWEEP_TIMEOUT
        candidates = await self._candidates(request, force=force, deadline=deadline)
        removed = 0
        for start in range(0, len(candidates), DELETE_BATCH_SIZE):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            deleted = await asyncio.gather(*(
                self._delete(request, image_id, min(remaining, REQUEST_TIMEOUT))
                for image_id in candidates[start:start + DELETE_BATCH_SIZE]
            ))
            removed += sum(deleted)
        if removed:
            log.info('QQ reclaimed %s old Pokémon card uploads', removed)
        return removed


_stores: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, bool], QQMediaStorage]] = WeakKeyDictionary()


def media_storage(api) -> QQMediaStorage:
    http = getattr(api, '_http', None)
    app_id = str(getattr(getattr(http, '_token', None), 'app_id', '') or '')
    if app_id:
        stores = _stores.setdefault(asyncio.get_running_loop(), {})
        key = app_id, bool(getattr(http, 'is_sandbox', False))
        if key not in stores:
            stores[key] = QQMediaStorage()
        return stores[key]
    # Compatible SDK wrappers may lack an application ID. Keep their state
    # on the client instance for the duration of its connection.
    storage = getattr(api, '_pokemon_media_storage', None)
    if storage is None:
        storage = api._pokemon_media_storage = QQMediaStorage()
    return storage
