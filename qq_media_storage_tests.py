"""Exercise QQ material quota recovery on a fake API without network access."""

from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

from qq_media_storage import (
    MATERIAL_COMPLETE,
    MATERIAL_PREPARE,
    MATERIALS,
    MINIMUM_AGE,
    QQMediaStorage,
    media_storage,
)


class QQError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def image(image_id: str, created_at: object, file_name: str = 'pokemon-card-93af1b8f293a.png') -> dict:
    return {'image_id': image_id, 'file_name': file_name, 'created_at': created_at}


def deletion(image_id: str):
    return call('DELETE', f'{MATERIALS}/{image_id}/delete')


class QQMediaStorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.storage = QQMediaStorage()
        self.now = int(time.time())
        self.old = str(self.now - MINIMUM_AGE - 60)
        self.oldest = str(self.now - MINIMUM_AGE - 120)

    async def test_threshold_reads_all_pages_before_deleting_oldest_owned_images(self) -> None:
        newer = image('own_newer', self.old)
        older = image('own_older', self.oldest, 'pokemon-card-123456789abc.jpeg')
        recent = image('own_recent', str(self.now))
        invalid_timestamp = image('bad_timestamp', self.old + ' seconds')
        invalid_id = image('../unsafe', self.old)
        foreign = image('foreign', self.old, 'other-plugin-93af1b8f293a.png')
        lookalike = image('lookalike', self.old, 'pokemon-card-93af1b8f293a.png.bak')
        request = AsyncMock(side_effect=[
            {'total': '90', 'images': [newer, recent, invalid_id], 'next_cursor': '+/=& one'},
            {'images': [older, foreign, lookalike, invalid_timestamp, newer], 'next_cursor': ''},
            {}, {}, {'upload_id': 'new_upload'},
        ])
        payload = {'file_name': 'pokemon-card-12345678abcd.webp'}

        self.assertEqual(
            await self.storage.upload_step(request, MATERIAL_PREPARE, payload), {'upload_id': 'new_upload'},
        )
        self.assertEqual(request.await_args_list, [
            call('GET', MATERIALS), call('GET', f'{MATERIALS}?cursor=%2B%2F%3D%26+one'),
            deletion('own_older'), deletion('own_newer'), call('POST', MATERIAL_PREPARE, payload),
        ])

    async def test_below_threshold_leaves_materials_and_rate_limits_listing(self) -> None:
        request = AsyncMock(side_effect=[
            {'total': '89', 'images': [image('own_old', self.old)], 'next_cursor': 'more'}, {}, {},
        ])

        await self.storage.upload_step(request, MATERIAL_PREPARE, {})
        await self.storage.upload_step(request, MATERIAL_PREPARE, {})

        self.assertEqual(request.await_args_list, [
            call('GET', MATERIALS), call('POST', MATERIAL_PREPARE, {}), call('POST', MATERIAL_PREPARE, {}),
        ])

    async def test_quota_error_forces_cleanup_and_retries_same_step_once(self) -> None:
        for path in (MATERIAL_PREPARE, MATERIAL_COMPLETE):
            with self.subTest(path=path):
                storage = QQMediaStorage()
                request = AsyncMock(side_effect=[
                    *([{'total': '89', 'images': []}] if path == MATERIAL_PREPARE else []),
                    QQError('40035007'), {'total': '100', 'images': [image('own_old', self.old)]},
                    {}, QQError('40035007'),
                ])
                payload = {'request_payload': 'original'}

                with self.assertRaises(QQError):
                    await storage.upload_step(request, path, payload)

                self.assertEqual(request.await_args_list, [
                    *([call('GET', MATERIALS)] if path == MATERIAL_PREPARE else []),
                    call('POST', path, payload), call('GET', MATERIALS), deletion('own_old'),
                    call('POST', path, payload),
                ])

    async def test_full_store_without_eligible_images_keeps_original_failure(self) -> None:
        failure = QQError('40035007')
        request = AsyncMock(side_effect=[
            failure, {'total': '100', 'images': [image('foreign', self.old, 'other.png')]},
        ])

        with self.assertRaises(QQError) as exc:
            await self.storage.upload_step(request, MATERIAL_COMPLETE, {})

        self.assertIs(exc.exception, failure)
        self.assertEqual(request.await_args_list, [call('POST', MATERIAL_COMPLETE, {}), call('GET', MATERIALS)])

    async def test_quota_cleanup_skips_in_flight_image_until_final_release(self) -> None:
        active = image('own_active', self.old)
        request = AsyncMock(side_effect=[
            {'image_id': 'own_active'}, {'image_id': 'own_active'},
            {'total': '100', 'images': [active, image('own_unused', self.old)]}, {}, {}, {},
        ])

        await self.storage.upload_step(request, MATERIAL_COMPLETE, {})
        await self.storage.upload_step(request, MATERIAL_COMPLETE, {})
        await self.storage.upload_step(request, MATERIAL_PREPARE, {})
        await self.storage.release(request, 'own_active')

        self.assertEqual(request.await_args_list, [
            call('POST', MATERIAL_COMPLETE, {}), call('POST', MATERIAL_COMPLETE, {}),
            call('GET', MATERIALS), deletion('own_unused'), call('POST', MATERIAL_PREPARE, {}),
        ])
        await self.storage.release(request, 'own_active')
        self.assertEqual(request.await_args_list[-1], deletion('own_active'))

    async def test_limits_cleanup_to_current_bot_and_environment(self) -> None:
        def api(app_id: str, sandbox: bool = False) -> SimpleNamespace:
            return SimpleNamespace(_http=SimpleNamespace(
                _token=SimpleNamespace(app_id=app_id), is_sandbox=sandbox,
            ))

        prod = media_storage(api('app-1'))
        self.assertIs(prod, media_storage(api('app-1')))
        self.assertIsNot(prod, media_storage(api('app-1', sandbox=True)))
        self.assertIsNot(prod, media_storage(api('app-2')))


if __name__ == '__main__':
    unittest.main()
