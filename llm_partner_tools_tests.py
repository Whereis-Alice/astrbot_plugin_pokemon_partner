"""Partner LLM tools share the command's state and work on multiple platforms."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

_runtime = tempfile.TemporaryDirectory(prefix="partner-llm-sdk-")
os.environ.setdefault("ASTRBOT_ROOT", _runtime.name)

import main
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import Plain
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from gacha import GachaRules
from partner_service import PartnerService
from pokedex_db import PokedexDB


class Event(AstrMessageEvent):
    def __init__(self, platform, *, group="group-1", sender="trainer-1"):
        raw = {"group_openid": group, "author": {"user_openid": sender}} if platform == "qq_official" else {}
        message = SimpleNamespace(
            type=MessageType.GROUP_MESSAGE,
            message=[Plain("宝可梦")],
            sender=SimpleNamespace(user_id=sender, nickname="小智"),
            self_id="bot",
            group_id=group,
            raw_message=raw,
            message_id="incoming",
        )
        super().__init__("宝可梦", message, PlatformMetadata(platform, "test", "test"), group)


class LlmPartnerToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="partner-llm-state-")
        self.addCleanup(self.temp.cleanup)
        self.plugin = object.__new__(main.PokemonPartnerPlugin)
        self.plugin.config = {"gacha_enabled": True}
        self.plugin.partner_service = PartnerService.create(
            PokedexDB(), Path(self.temp.name), GachaRules.from_config({}),
        )
        self.store = self.plugin.partner_service.store
        self.kv = {}
        self.plugin._draw_details_lock = asyncio.Lock()

        async def get_kv(key, default=None):
            return self.kv.get(key, default)

        async def put_kv(key, value):
            self.kv[key] = value

        self.plugin.get_kv_data = get_kv
        self.plugin.put_kv_data = put_kv

    def run_tool(self, method, event, *args, **kwargs):
        return asyncio.run(getattr(self.plugin, method)(event, *args, **kwargs))

    def test_collection_keyword_search_checks_all_pages_in_each_platform_scope(self):
        for platform in ("qq_official", "aiocqhttp", "snowluma"):
            with self.subTest(platform=platform):
                event = Event(platform, group=f"group-{platform}")
                scope, user, _ = self.plugin._scope(event)
                with self.store._transaction():
                    profile = self.store._profile(scope, user)
                    profile["owned"] = {
                        partner.key: {"normal": 1, "shiny": 0}
                        for partner in self.store.partners[:60]
                    }
                    profile["owned"]["151"] = {"normal": 0, "shiny": 2}
                    self.store._save()
                found = self.run_tool("tool_partner_collection", event, keyword="梦幻")
                self.assertIn("已收集 #0151 梦幻", found)
                self.assertIn("普通×0，闪光×2", found)
                found_number = self.run_tool("tool_partner_collection", event, keyword="151")
                self.assertIn("已收集 #0151 梦幻", found_number)
                missing = self.run_tool("tool_partner_collection", event, keyword="超梦")
                self.assertIn("尚未收集 #0150 超梦", missing)
                unknown = self.run_tool("tool_partner_collection", event, keyword="不存在的宝可梦")
                self.assertIn("无法唯一识别", unknown)
                first_page = self.run_tool("tool_partner_collection", event)
                self.assertIn("第 1/4 页", first_page)
                self.assertNotIn("#0151 梦幻", first_page)

    def test_draw_respects_disabled_and_shared_command_event_marker(self):
        self.plugin.partner_service.store.draw = Mock()
        self.plugin.config["gacha_enabled"] = False
        disabled = Event("aiocqhttp")
        self.assertIn("已关闭", self.run_tool("tool_partner_draw", disabled))
        self.plugin.partner_service.store.draw.assert_not_called()
        self.assertFalse(disabled.get_extra(f"{main.PLUGIN_ID}:daily_draw_dispatched", False))

        self.plugin.config["gacha_enabled"] = True
        for platform in ("qq_official", "aiocqhttp", "snowluma"):
            with self.subTest(platform=platform):
                event = Event(platform)
                event.set_extra(f"{main.PLUGIN_ID}:daily_draw_dispatched", True)
                self.assertIn("已经执行过", self.run_tool("tool_partner_draw", event))
                self.plugin.partner_service.store.draw.assert_not_called()

    def test_repeated_draw_tool_calls_share_event_marker(self):
        for platform in ("qq_official", "aiocqhttp", "snowluma"):
            with self.subTest(platform=platform):
                event = Event(platform, group=f"group-{platform}")
                first = self.run_tool("tool_partner_draw", event)
                self.assertIn("的今日宝可梦是", first)
                self.assertNotIn("抽卡详情", first)
                result = self.run_tool("tool_partner_draw", event)
                self.assertIn("已经执行过", result)
                scope, user, _ = self.plugin._scope(event)
                self.assertEqual(self.store.get_profile(scope, user).used_today, 1)


if __name__ == "__main__":
    unittest.main()
