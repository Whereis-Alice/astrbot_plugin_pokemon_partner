"""Pokédex detail requests return images and preserve drawn variants."""

import asyncio
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image as PillowImage

_runtime = tempfile.TemporaryDirectory(prefix="pokemon-draw-details-sdk-")
os.environ.setdefault("ASTRBOT_ROOT", _runtime.name)

import main
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import Image, Plain
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.star.filter.command import CommandFilter
from astrbot.core.star.star_handler import star_handlers_registry
from gacha import DrawItem, DrawOutcome, GachaRules
from partner_service import PartnerService
from pokedex_db import PokedexDB


class Event(AstrMessageEvent):
    def __init__(self, platform="aiocqhttp"):
        raw = {"group_openid": "group", "author": {"user_openid": "user"}} if platform == "qq_official" else {}
        message = SimpleNamespace(
            type=MessageType.GROUP_MESSAGE, message=[Plain("宝可梦详情 25")],
            sender=SimpleNamespace(user_id="user", nickname="小智"),
            self_id="bot", group_id="group", raw_message=raw, message_id="message",
        )
        super().__init__("宝可梦详情 25", message, PlatformMetadata(platform, "test", "test"), "group")


class DrawDetailsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pokemon-draw-details-")
        self.addCleanup(self.temp.cleanup)
        self.plugin = object.__new__(main.PokemonPartnerPlugin)
        self.plugin.db = PokedexDB()
        self.plugin.config = {"enable_image_card": False, "pokemon_card_theme": "atlas"}
        self.plugin.champions = SimpleNamespace(exists=False)
        self.plugin.partner_service = PartnerService.create(
            self.plugin.db, Path(self.temp.name), GachaRules.from_config({"include_alternate_forms": True}),
        )
        self.plugin._artwork_bytes = AsyncMock(return_value=None)
        self.plugin._ensure_artwork = AsyncMock()
        output = io.BytesIO()
        PillowImage.new("RGB", (12, 20), "white").save(output, format="PNG")
        self.plugin.renderer = SimpleNamespace(render_pokemon=AsyncMock(return_value=output.getvalue()))

    def outcome(self, *keys, shiny=()):
        partners = self.plugin.partner_service.store.by_key
        items = tuple(DrawItem(
            key=key, dex=partners[key].dex, dex_raw=partners[key].dex_raw, name=partners[key].name,
            types=partners[key].types, bst=partners[key].bst, rarity=partners[key].rarity,
            shiny=index in shiny, is_new=True, dust=0, owned_count=0, row=partners[key].row,
        ) for index, key in enumerate(keys))
        return DrawOutcome(items, len(items), 1, 3, 2, 0, 0, 0, False)

    def invoke(self, event, keyword):
        async def collect():
            return [result async for result in self.plugin.cmd_pokemon_detail(event, keyword)]
        return asyncio.run(collect())

    def test_single_detail_sends_only_image_on_each_platform(self):
        for platform in ("qq_official", "aiocqhttp", "snowluma"):
            with self.subTest(platform=platform):
                results = self.invoke(Event(platform), "25")
                self.assertEqual(len(results), 1)
                self.assertEqual(len(results[0].chain), 1)
                self.assertIsInstance(results[0].chain[0], Image)
                self.assertEqual(self.plugin.renderer.render_pokemon.await_args.args[0]["id"], "25")
                self.assertEqual(self.plugin.renderer.render_pokemon.await_args.kwargs["theme"], "atlas")

    def test_multi_detail_preserves_form_and_shiny_and_sends_one_image(self):
        outcome = self.outcome("25", "487:起源形态", shiny={1})
        query = self.plugin._draw_detail_query(outcome)
        self.assertEqual(query, "25,闪光487:起源形态")
        results = self.invoke(Event("qq_official"), query)
        rows = [call.args[0] for call in self.plugin.renderer.render_pokemon.await_args_list]
        self.assertEqual(rows[0]["id"], "25")
        self.assertEqual(rows[1]["id"], "487")
        self.assertEqual(rows[1]["form_name"], "起源形态")
        self.assertTrue(rows[1]["_artwork_shiny"])
        self.plugin._ensure_artwork.assert_awaited_once_with([rows[1]])
        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0].chain), 1)
        self.assertIsInstance(results[0].chain[0], Image)

    def test_name_and_number_do_not_depend_on_draw_history(self):
        for query in ("皮卡丘", "25"):
            with self.subTest(query=query):
                self.assertIsInstance(self.invoke(Event(), query)[0].chain[0], Image)

    def test_regular_pokemon_card_uses_the_selected_theme(self):
        async def collect():
            return [result async for result in self.plugin._send_pokemon(
                Event(), dict(self.plugin.db.pokemon("25")), card=True,
            )]

        self.plugin.config["enable_image_card"] = True
        self.plugin._artwork_bytes = AsyncMock(return_value=None)
        self.plugin.renderer.render_pokemon.return_value = b"image-bytes"
        asyncio.run(collect())
        self.assertEqual(self.plugin.renderer.render_pokemon.await_args.kwargs["theme"], "atlas")

    def test_command_filter_receives_the_full_multi_draw_query(self):
        event = Event()
        event.message_str = "宝可梦详情 25, Mr. Mime"
        event.is_at_or_wake_command = True
        metadata = star_handlers_registry.get_handler_by_full_name("main_cmd_pokemon_detail")
        command = next(item for item in metadata.event_filters if isinstance(item, CommandFilter))
        self.assertTrue(command.filter(event, {}))
        self.assertEqual(event.get_extra("parsed_params")["keyword"], "25, Mr. Mime")

    def test_multi_card_composite_uses_two_columns_and_smaller_payload(self):
        first = io.BytesIO()
        second = io.BytesIO()
        PillowImage.new("RGB", (1080, 5188), "white").save(first, format="PNG")
        PillowImage.new("RGB", (1080, 5188), "black").save(second, format="PNG")
        combined = main.PokemonPartnerPlugin._combine_detail_images([first.getvalue(), second.getvalue()])
        with PillowImage.open(io.BytesIO(combined)) as image:
            self.assertEqual(image.size, (1464, 3459))
        self.assertLess(len(combined), len(first.getvalue()) + len(second.getvalue()))

    def test_ten_real_duplicate_cards_form_a_compact_single_image(self):
        db = PokedexDB()
        row = dict(db.pokemon("122"))
        renderer = main.CardRenderer()
        card = renderer.render_pokemon_sync(row, db)
        self.assertIsNotNone(card)

        combined = main.PokemonPartnerPlugin._combine_detail_images([card] * 10)
        with PillowImage.open(io.BytesIO(card)) as single, PillowImage.open(io.BytesIO(combined)) as image:
            self.assertEqual(image.width, 1464)
            self.assertLess(image.height, 20000)
            self.assertLess(image.height, single.height * 4)
        self.assertLess(len(combined), len(card) * 6)

    def test_invalid_item_prevents_partial_image_output(self):
        results = self.invoke(Event(), "25,999999")
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0].chain[0], Plain)
        self.plugin.renderer.render_pokemon.assert_not_awaited()

    def test_duplicate_conversion_copy_only_appears_for_duplicate_draws(self):
        fresh = self.plugin._draw_text(self.outcome("25"), "小智")
        self.assertNotIn("已自动折算成星尘", fresh)
        item = self.outcome("25").items[0]
        repeated_item = DrawItem(
            key=item.key, dex=item.dex, dex_raw=item.dex_raw, name=item.name, types=item.types,
            bst=item.bst, rarity=item.rarity, shiny=item.shiny, is_new=False, dust=2,
            owned_count=1, row=item.row,
        )
        outcome = DrawOutcome((repeated_item,), 1, 1, 3, 2, 2, 0, 0, False)
        self.assertIn("已自动折算成星尘；使用“兑换宝可梦 名称”可定向获得。", self.plugin._draw_text(outcome, "小智"))


if __name__ == "__main__":
    unittest.main()
