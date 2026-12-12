"""Draw detail links remain tied to the owner, platform scope, and exact form."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

_runtime = tempfile.TemporaryDirectory(prefix="pokemon-draw-details-sdk-")
os.environ.setdefault("ASTRBOT_ROOT", _runtime.name)

import main
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import Plain
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from gacha import DrawOutcome, DrawItem, GachaRules
from partner_service import PartnerService
from pokedex_db import PokedexDB


class Event(AstrMessageEvent):
    def __init__(self, text="抽卡详情", platform="aiocqhttp", group="group-a", user="user-a"):
        raw = {"group_openid": group, "author": {"user_openid": user}} if platform == "qq_official" else {}
        message = SimpleNamespace(
            type=MessageType.GROUP_MESSAGE, message=[Plain(text)], sender=SimpleNamespace(user_id=user, nickname="小智"),
            self_id="bot", group_id=group, raw_message=raw, message_id="message",
        )
        super().__init__(text, message, PlatformMetadata(platform, "test", "test"), group)


class DrawDetailsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pokemon-draw-details-")
        self.addCleanup(self.temp.cleanup)
        self.plugin = object.__new__(main.PokemonPartnerPlugin)
        self.plugin.config = {"enable_image_card": True}
        self.plugin.context = SimpleNamespace(get_config=lambda _umo: {"wake_prefix": ["/"]})
        rules = GachaRules.from_config({"include_alternate_forms": True})
        self.plugin.partner_service = PartnerService.create(PokedexDB(), Path(self.temp.name), rules)
        self.data = {}

        async def get(key, default=None):
            return self.data.get(key, default)

        async def put(key, value):
            self.data[key] = value

        self.plugin.get_kv_data = get
        self.plugin.put_kv_data = put
        self.plugin._draw_details_lock = asyncio.Lock()

    def await_result(self, awaitable):
        return asyncio.run(awaitable)

    def outcome(self, *keys, shiny=()):
        partners = self.plugin.partner_service.store.by_key
        items = tuple(DrawItem(
            key=key, dex=partners[key].dex, dex_raw=partners[key].dex_raw, name=partners[key].name,
            types=partners[key].types, bst=partners[key].bst, rarity=partners[key].rarity,
            shiny=index in shiny, is_new=True, dust=0, owned_count=0, row=partners[key].row,
        ) for index, key in enumerate(keys))
        return DrawOutcome(items, len(items), 1, 3, 2, 0, 0, 0, False)

    def invoke(self, event, draw_id, selection=""):
        async def collect():
            return [result async for result in self.plugin.cmd_pokemon_from_draw(event, draw_id, selection)]
        return self.await_result(collect())

    def test_single_form_detail_renders_the_exact_recent_draw_for_official_and_other_bots(self):
        for platform in ("qq_official", "aiocqhttp", "snowluma"):
            with self.subTest(platform=platform):
                event = Event(platform=platform)
                outcome = self.outcome("487:起源形态")
                draw_id = self.await_result(self.plugin._remember_draw_details(event, outcome, *self.plugin._scope(event)[:2]))
                sent = []

                async def send(_event, row, card):
                    sent.append((row, card))
                    yield _event.plain_result(row["form_name"])

                self.plugin._send_pokemon = send
                results = self.invoke(Event(platform=platform), draw_id)
                self.assertEqual(sent[0][0]["form_name"], "起源形态")
                self.assertTrue(sent[0][1])
                self.assertEqual(results[0].chain[0].text, "起源形态")

    def test_multi_draw_selects_the_requested_result_and_preserves_shiny(self):
        event = Event("抽卡详情")
        partners = self.plugin.partner_service.store.by_key
        origin_key = next(key for key, partner in partners.items()
                          if partner.dex == 487 and partner.row.get("form_name"))
        outcome = self.outcome("25", origin_key, shiny={1})
        draw_id = self.await_result(self.plugin._remember_draw_details(event, outcome, *self.plugin._scope(event)[:2]))
        prefetch = AsyncMock()
        self.plugin._ensure_artwork = prefetch
        sent = []

        async def send(_event, row, card):
            sent.append(row)
            yield _event.plain_result(row.get("name_zh", ""))

        self.plugin._send_pokemon = send
        menu = self.invoke(Event(), draw_id)
        self.assertIn("1.", menu[0].chain[0].text)
        self.assertIn("2.", menu[0].chain[0].text)
        result = self.invoke(Event(), draw_id, "2")
        self.assertEqual(sent[0]["id"], "487")
        self.assertTrue(sent[0]["form_name"])
        self.assertTrue(sent[0]["_artwork_shiny"])
        prefetch.assert_awaited_once_with([sent[0]])
        self.assertEqual(len(result), 1)

    def test_draw_details_are_scoped_to_the_original_group_and_user(self):
        owner = Event(user="user-a", group="group-a")
        draw_id = self.await_result(self.plugin._remember_draw_details(
            owner, self.outcome("25"), *self.plugin._scope(owner)[:2],
        ))
        requested = []

        async def send(_event, row, card):
            requested.append(row)
            yield _event.plain_result(row["name_zh"])

        self.plugin._send_pokemon = send
        for event in (Event(user="user-b", group="group-a"), Event(user="user-a", group="group-b")):
            result = self.invoke(event, draw_id)
            self.assertIn("已过期", result[0].chain[0].text)
        self.assertEqual(requested, [])

    def test_unknown_or_expired_draw_id_never_shows_a_different_pokemon(self):
        result = self.invoke(Event(), "000000000000")
        self.assertIn("已过期", result[0].chain[0].text)
        invalid = self.invoke(Event(), "not-a-token")
        self.assertIn("详细资料", invalid[0].chain[0].text)

    def test_duplicate_conversion_copy_only_appears_for_duplicate_draws(self):
        fresh = self.plugin._draw_text(self.outcome("25"), "小智")
        self.assertNotIn("已自动折算成星尘", fresh)
        duplicate = self.outcome("25")
        item = duplicate.items[0]
        repeated_item = DrawItem(
            key=item.key, dex=item.dex, dex_raw=item.dex_raw, name=item.name, types=item.types,
            bst=item.bst, rarity=item.rarity, shiny=item.shiny, is_new=False, dust=2,
            owned_count=1, row=item.row,
        )
        repeated_outcome = DrawOutcome((repeated_item,), 1, 1, 3, 2, 2, 0, 0, False)
        repeated = self.plugin._draw_text(repeated_outcome, "小智")
        self.assertIn("已自动折算成星尘；使用“兑换宝可梦 名称”可定向获得。", repeated)


if __name__ == "__main__":
    unittest.main()
