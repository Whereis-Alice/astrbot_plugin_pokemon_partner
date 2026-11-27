"""Exercise the optional ImgBed Ferry contract without uploading files."""

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from qq_imgbed import ImgbedError, upload_image


class ImgbedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.upload = AsyncMock(return_value={
            'success': True, 'url': 'https://images.example.com/cards/card(1).png?view=full',
        })
        self.meta = SimpleNamespace(activated=True, star_cls=SimpleNamespace(upload_asset=self.upload))
        self.context = SimpleNamespace(get_registered_star=Mock(return_value=self.meta))
        self.event = object()
        self.card = b'original card bytes'

    async def send(self):
        return await upload_image(self.context, self.event, self.card, 'png', 'image/png')

    async def test_passes_original_bytes_in_the_ferry_asset_contract(self):
        self.assertEqual(await self.send(), 'https://images.example.com/cards/card%281%29.png?view=full')
        self.context.get_registered_star.assert_called_once_with('astrbot_plugin_imgbed_ferry')
        event, asset = self.upload.await_args.args
        self.assertIs(event, self.event)
        self.assertEqual(self.upload.await_args.kwargs, {
            'folder': 'pokemon_partner', 'compress': False, 'output_format': 'plain',
        })
        digest = hashlib.sha256(self.card).hexdigest()
        self.assertEqual(asset['provider'], 'astrbot_plugin_pokemon_partner')
        self.assertEqual(asset['api_version'], 1)
        self.assertEqual(asset['sha256'], digest)
        self.assertEqual(asset['asset_id'], digest)
        self.assertEqual(asset['filename'], f'pokemon-card-{digest[:24]}.png')
        self.assertEqual(asset['mime_type'], 'image/png')
        self.assertEqual(asset['size'], len(self.card))
        self.assertEqual(asset['expires_at'] - asset['created_at'], 30)
        self.assertEqual(await asset['read_bytes'](), self.card)

    async def test_missing_or_disabled_ferry_is_reported_without_upload(self):
        for meta in (None, SimpleNamespace(), SimpleNamespace(activated=False, star_cls=self.meta.star_cls)):
            with self.subTest(meta=meta):
                self.context.get_registered_star.return_value = meta
                with self.assertRaisesRegex(ImgbedError, '^ferry_unavailable$'):
                    await self.send()
        self.upload.assert_not_awaited()

    async def test_ferry_failure_does_not_disclose_upstream_details(self):
        for response, error in (
            (None, 'invalid_receipt'),
            ({'success': False, 'code': 'forbidden', 'error': 'private URL'}, 'forbidden'),
            ({'success': False, 'code': 'private URL'}, 'upload_failed'),
        ):
            self.upload.return_value = response
            with self.assertRaisesRegex(ImgbedError, f'^{error}$'):
                await self.send()
        self.upload.side_effect = RuntimeError('private URL')
        with self.assertRaisesRegex(ImgbedError, '^ferry_error$'):
            await self.send()

    async def test_rejects_unsafe_or_non_public_image_urls(self):
        for url in (
            None, 'http://images.example.com/card.png', 'https://me@images.example.com/card.png',
            'https://127.0.0.1/card.png', 'https://[::1]/card.png', 'https://127.1/card.png',
            'https://assets.internal/card.png', 'https://host/card.png',
            'https://images.example.com/invalid\ncard.png', 'https://images.example.com\\@example.com/card.png',
        ):
            with self.subTest(url=url):
                self.upload.return_value = {'success': True, 'url': url}
                with self.assertRaisesRegex(ImgbedError, '^invalid_url$'):
                    await self.send()


if __name__ == '__main__':
    unittest.main()
