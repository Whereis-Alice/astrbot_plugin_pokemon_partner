"""Card theme palettes keep Pokémon details readable across light and dark surfaces."""

import asyncio
import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from card_renderer import CARD_THEMES, CardRenderer, _badge_text_color
from pokedex_db import PokedexDB


class CardRendererThemeTests(unittest.TestCase):
    def setUp(self):
        self.db = PokedexDB()
        self.row = self.db.pokemon("215")

    def render(self, theme):
        return CardRenderer(theme=theme).render_pokemon_sync(self.row, self.db)

    def render_with_text_colors(self, theme):
        calls = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, *args, **kwargs):
            calls.append((text, kwargs.get("fill")))
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            output = self.render(theme)
        return output, calls

    def test_each_theme_uses_its_canvas_and_text_palette(self):
        for theme, colors in CARD_THEMES.items():
            with self.subTest(theme=theme):
                output, calls = self.render_with_text_colors(theme)

                with Image.open(io.BytesIO(output)) as image:
                    self.assertEqual(image.getpixel((2, 2))[:3], colors["background"])
                    if theme == "atlas":
                        self.assertEqual(image.getpixel((900, 140))[:3], colors["panel"])
                name_color = next(color for text, color in calls if text.startswith("#0215"))
                self.assertEqual(name_color, colors["text"])
                if colors["accent"]:
                    self.assertIn(colors["accent"], [color for _, color in calls])

    def test_unknown_theme_falls_back_to_classic(self):
        output = CardRenderer(theme="unknown").render_pokemon_sync(self.row, self.db)
        with Image.open(io.BytesIO(output)) as image:
            self.assertEqual(image.getpixel((2, 2))[:3], CARD_THEMES["classic"]["background"])

    def test_badges_use_dark_text_on_light_type_and_generation_colors(self):
        self.assertEqual(_badge_text_color((61, 206, 243)), (39, 45, 49))
        self.assertEqual(_badge_text_color((188, 142, 0)), (39, 45, 49))
        self.assertEqual(_badge_text_color((255, 128, 0)), (39, 45, 49))
        self.assertEqual(_badge_text_color((41, 128, 239)), (255, 255, 255))

    def test_concurrent_rendering_keeps_explicit_themes_isolated(self):
        async def render_both():
            renderer = CardRenderer()
            return await asyncio.gather(
                renderer.render_pokemon(self.row, self.db, theme="atlas"),
                renderer.render_pokemon(self.row, self.db, theme="night"),
            )

        atlas, night = asyncio.run(render_both())
        with Image.open(io.BytesIO(atlas)) as image:
            self.assertEqual(image.getpixel((2, 2))[:3], CARD_THEMES["atlas"]["background"])
        with Image.open(io.BytesIO(night)) as image:
            self.assertEqual(image.getpixel((2, 2))[:3], CARD_THEMES["night"]["background"])


if __name__ == "__main__":
    unittest.main()
