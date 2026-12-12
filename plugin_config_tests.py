"""Grouped AstrBot config storage retains the plugin's established flat API."""

import json
import os
from pathlib import Path
import tempfile
import unittest

_runtime = tempfile.TemporaryDirectory(prefix="partner-config-schema-")
os.environ.setdefault("ASTRBOT_ROOT", _runtime.name)

from plugin_config import GROUP_MARKER, PluginConfig, flat_schema
from astrbot.api import AstrBotConfig


class PluginConfigTests(unittest.TestCase):
    def test_legacy_flat_settings_migrate_into_foldable_groups_without_value_loss(self):
        schema = json.loads(Path(__file__).with_name("_conf_schema.json").read_text(encoding="utf-8"))
        config = {
            "gacha_enabled": False,
            "draws_per_command": 8,
            "rarity_weights": {"C": 60, "R": 25, "SR": 10, "SSR": 5},
            "qq_official_mode": "off",
            "qq_official_draw_image_height": 350,
            "pokemon_card_theme": "night",
        }

        flat = PluginConfig(config, schema)

        self.assertFalse(flat["gacha_enabled"])
        self.assertEqual(flat["draws_per_command"], 8)
        self.assertEqual(flat["rarity_weights"]["C"], 60)
        self.assertEqual(flat["qq_official_mode"], "off")
        self.assertEqual(flat["qq_official_draw_image_height"], 350)
        self.assertEqual(flat["pokemon_card_theme"], "night")
        self.assertTrue(config[GROUP_MARKER])
        self.assertEqual(config["draw_settings"]["draws_per_command"], 8)
        self.assertEqual(config["rarity_settings"]["rarity_weights"]["SSR"], 5)

    def test_grouped_settings_remain_flat_for_existing_callers_and_updates(self):
        schema = json.loads(Path(__file__).with_name("_conf_schema.json").read_text(encoding="utf-8"))
        config = {
            GROUP_MARKER: True,
            "draw_settings": {"gacha_enabled": True, "daily_draw_limit": 3},
            "official_qq_settings": {"qq_official_mode": "auto"},
        }
        flat = PluginConfig(config, schema)

        self.assertEqual(flat.get("daily_draw_limit"), 3)
        self.assertEqual(config["daily_draw_limit"], 3)
        self.assertEqual(dict(flat)["qq_official_mode"], "auto")
        values = dict(flat)
        values["daily_draw_limit"] = 9
        values["qq_official_mode"] = "off"
        flat.replace_flat(values)

        self.assertEqual(config["draw_settings"]["daily_draw_limit"], 9)
        self.assertEqual(config["daily_draw_limit"], 9)
        self.assertEqual(config["official_qq_settings"]["qq_official_mode"], "off")
        self.assertEqual(config["qq_official_mode"], "off")

    def test_native_plugin_schema_exposes_only_foldable_groups_and_hidden_legacy_aliases(self):
        schema = json.loads(Path(__file__).with_name("_conf_schema.json").read_text(encoding="utf-8"))
        groups = [value for value in schema.values() if value.get("config_group")]

        self.assertGreaterEqual(len(groups), 6)
        self.assertTrue(all(group["type"] == "object" and group["collapsed"] for group in groups))
        self.assertTrue(all(field.get("invisible") for key, field in schema.items()
                            if key in flat_schema(schema)))
        self.assertEqual(len(flat_schema(schema)), len({key for group in groups for key in group["items"]}))

    def test_astrbot_schema_parser_accepts_foldable_groups_and_legacy_aliases(self):
        schema = json.loads(Path(__file__).with_name("_conf_schema.json").read_text(encoding="utf-8"))
        config = AstrBotConfig.__new__(AstrBotConfig)._config_schema_to_default_config(schema)
        self.assertEqual(config["draw_settings"]["daily_draw_limit"], 3)
        self.assertEqual(config["daily_draw_limit"], 3)
        self.assertFalse(config[GROUP_MARKER])


if __name__ == "__main__":
    unittest.main()
