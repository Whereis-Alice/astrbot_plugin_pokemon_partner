"""Upload generated cards through the optional ImgBed Ferry asset API."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.star import Context

FERRY_PLUGIN = 'astrbot_plugin_imgbed_ferry'
ASSET_SOURCE = 'astrbot_plugin_pokemon_partner'
FERRY_ERRORS = frozenset({
    'integration_disabled', 'not_configured', 'invalid_asset', 'asset_expired',
    'file_missing', 'hash_mismatch', 'invalid_signature', 'forbidden',
    'quota_exceeded', 'too_large', 'upload_failed',
})
DOMAIN_NAME = re.compile(
    r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}', re.IGNORECASE,
)


class ImgbedError(RuntimeError):
    """Report a safe failure reason without including URLs or upstream errors."""


def _markdown_image_url(value: object) -> str:
    if not isinstance(value, str) or re.search(r'[\s\x00-\x1f\x7f<>\\]', value):
        raise ImgbedError('invalid_url')
    try:
        url = urlsplit(value)
        host = (url.hostname or '').rstrip('.')
        port = url.port
    except ValueError:
        raise ImgbedError('invalid_url') from None
    if url.scheme != 'https' or not host or url.username is not None or url.password is not None or port == 0:
        raise ImgbedError('invalid_url')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Require a DNS suffix that can serve a publicly hosted image.
        try:
            domain = host.encode('idna').decode('ascii')
        except UnicodeError:
            raise ImgbedError('invalid_url') from None
        if not DOMAIN_NAME.fullmatch(domain):
            raise ImgbedError('invalid_url') from None
        if domain.lower().rsplit('.', 1)[-1] in {'localhost', 'local', 'internal', 'home', 'lan'}:
            raise ImgbedError('invalid_url') from None
    else:
        if not address.is_global or address.is_multicast:
            raise ImgbedError('invalid_url')
    return value.replace('(', '%28').replace(')', '%29')


async def upload_image(context: Context | None, event: AstrMessageEvent, data: bytes,
                       extension: str, mime: str) -> str:
    """Return the Markdown-safe HTTPS URL for a card uploaded at full quality."""
    lookup = getattr(context, 'get_registered_star', None)
    meta = lookup(FERRY_PLUGIN) if callable(lookup) else None
    if meta is None or getattr(meta, 'activated', True) is False:
        raise ImgbedError('ferry_unavailable')
    ferry = getattr(meta, 'star_cls', None) or getattr(meta, 'star', None)
    upload = getattr(ferry, 'upload_asset', None)
    if not callable(upload):
        raise ImgbedError('ferry_unavailable')

    digest = hashlib.sha256(data).hexdigest()
    now = time.time()

    async def read_bytes() -> bytes:
        return data

    asset = {
        'provider': ASSET_SOURCE,
        'api_version': 1,
        'asset_id': digest,
        'filename': f'pokemon-card-{digest[:24]}.{extension}',
        'mime_type': mime,
        'size': len(data),
        'sha256': digest,
        'created_at': now,
        'expires_at': now + 30,
        'read_bytes': read_bytes,
    }
    try:
        result = await upload(event, asset, folder='pokemon_partner', compress=False, output_format='plain')
    except Exception:  # noqa: BLE001 - cross-plugin errors can include private URLs
        raise ImgbedError('ferry_error') from None
    if not isinstance(result, Mapping):
        raise ImgbedError('invalid_receipt')
    if result.get('success') is not True:
        code = result.get('code')
        raise ImgbedError(code if isinstance(code, str) and code in FERRY_ERRORS else 'upload_failed')
    return _markdown_image_url(result.get('url'))
