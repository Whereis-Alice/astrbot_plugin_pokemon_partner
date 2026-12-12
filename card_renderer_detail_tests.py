"""Detailed Pokédex cards include the full Pokémon profile."""

import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from card_renderer import CardRenderer
from pokedex_db import PokedexDB


class PokemonDetailCardTests(unittest.TestCase):
    def test_full_profile_is_rendered_before_dex_entries_with_room_for_long_text(self):
        db = PokedexDB()
        row = dict(db.pokemon("360"))
        row["profile"] = "小果然介绍测试。" * 100 + "介绍结尾。"
        row["dex_entries"] = "第三世代：图鉴条目。"
        text_calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            text_calls.append((xy, text))
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            image = CardRenderer().render_pokemon_sync(row, db)

        self.assertIsNotNone(image)
        start = next(i for i, (_, text) in enumerate(text_calls) if text == "介绍")
        end = next(i for i, (_, text) in enumerate(text_calls) if text == "第三世代")
        rendered_profile = "".join(text for _, text in text_calls[start + 1 : end])
        self.assertEqual(rendered_profile, row["profile"])
        with Image.open(io.BytesIO(image)) as card:
            self.assertLess(max(xy[1] for xy, _ in text_calls), card.height - 16)

    def test_missing_profile_does_not_add_an_empty_section(self):
        db = PokedexDB()
        row = dict(db.pokemon("360"), profile="")
        text_calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            text_calls.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            image = CardRenderer().render_pokemon_sync(row, db)

        self.assertIsNotNone(image)
        self.assertNotIn("介绍", text_calls)
        self.assertIn("第三世代", text_calls)

    def test_supplementary_information_is_rendered_without_source_navigation(self):
        db = PokedexDB()
        row = dict(db.pokemon("360"))
        row.update(
            description="概述测试。",
            prototype="原型测试。",
            etymology="名称来源测试。",
            detail="补充测试。 如果您在寻找此宝可梦在Pokémon GO里的资料，请移步。 ← No.0359",
        )
        text_calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            text_calls.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            image = CardRenderer().render_pokemon_sync(row, db)

        self.assertIsNotNone(image)
        for text in ("概述测试。", "原型测试。", "名称来源测试。", "补充测试。"):
            self.assertIn(text, text_calls)
        self.assertNotIn("Pokémon GO", "".join(text_calls))
        self.assertNotIn("No.0359", "".join(text_calls))

    def test_real_data_preserves_all_supplementary_text_before_navigation(self):
        db = PokedexDB()
        row = db.pokemon("1")
        marker = "如果您在寻找此宝可梦在Pokémon GO里的资料"
        self.assertIn(marker, row["detail"])
        source_text = row["detail"].split(marker, 1)[0].strip()
        calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            calls.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            image = CardRenderer().render_pokemon_sync(row, db)

        self.assertIsNotNone(image)
        for title, key, next_title in (
            ("原型", "prototype", "名称由来"),
            ("名称由来", "etymology", "补充资料"),
        ):
            start, end = calls.index(title), calls.index(next_title)
            self.assertEqual("".join(calls[start + 1 : end]), row[key])
        start = calls.index("补充资料")
        self.assertEqual("".join(calls[start + 1 :]), source_text)

    def test_empty_supplementary_fields_do_not_add_empty_titles(self):
        db = PokedexDB()
        row = dict(db.pokemon("360"), description="", profile="", prototype="", etymology="", detail="")
        calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            calls.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            image = CardRenderer().render_pokemon_sync(row, db)

        self.assertIsNotNone(image)
        for title in ("概述", "介绍", "原型", "名称由来", "补充资料"):
            self.assertNotIn(title, calls)


if __name__ == "__main__":
    unittest.main()
