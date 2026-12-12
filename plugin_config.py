"""Expose flat runtime keys while storing settings in foldable AstrBot groups."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, MutableMapping
from copy import deepcopy
from pathlib import Path
from typing import Any

GROUP_MARKER = "__pokemon_partner_config_grouped_v1"


def _schema() -> dict[str, dict[str, Any]]:
    return json.loads((Path(__file__).parent / "_conf_schema.json").read_text(encoding="utf-8"))


def flat_schema(schema: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Return editable settings with their historical flat keys."""
    schema = schema or _schema()
    result: dict[str, dict[str, Any]] = {}
    for field in schema.values():
        if field.get("config_group") is True:
            result.update(field.get("items", {}))
        elif not field.get("invisible"):
            result[str(field.get("config_key") or "")] = dict(field)
    result.pop("", None)
    return result


class PluginConfig(MutableMapping[str, Any]):
    """Keep existing plugin code and dashboard keys flat over grouped storage."""

    def __init__(self, raw: MutableMapping[str, Any], schema=None):
        self.raw = raw
        self.schema = dict(schema or _schema())
        self.groups: dict[str, str] = {}
        self.defaults: dict[str, Any] = {}
        for group, definition in self.schema.items():
            if definition.get("config_group") is not True:
                continue
            for key, field in definition.get("items", {}).items():
                self.groups[key] = group
                self.defaults[key] = deepcopy(field.get("default"))
            group_values = self.raw.get(group)
            if not isinstance(group_values, MutableMapping):
                group_values = {}
                self.raw[group] = group_values
            for key, field in definition.get("items", {}).items():
                group_values.setdefault(key, deepcopy(field.get("default")))
        self._migrate_legacy_keys()

    def _migrate_legacy_keys(self) -> None:
        already_grouped = bool(self.raw.get(GROUP_MARKER, False))
        if not already_grouped:
            for key, group in self.groups.items():
                group_values = self.raw.get(group)
                if not isinstance(group_values, MutableMapping):
                    group_values = {}
                    self.raw[group] = group_values
                legacy = self.raw.get(key, self.defaults[key])
                current = group_values.get(key, self.defaults[key])
                if legacy != self.defaults[key] and current == self.defaults[key] or key not in group_values:
                    group_values[key] = deepcopy(legacy)
            self.raw[GROUP_MARKER] = True

        aliases_changed = False
        for key, group in self.groups.items():
            grouped_value = self.raw[group].get(key, self.defaults[key])
            if key not in self.raw or self.raw[key] != grouped_value:
                self.raw[key] = deepcopy(grouped_value)
                aliases_changed = True
        if aliases_changed or not already_grouped:
            self.save_config()

    def __getitem__(self, key: str) -> Any:
        if key not in self.groups:
            raise KeyError(key)
        return self.raw[self.groups[key]][key]

    def __setitem__(self, key: str, value: Any) -> None:
        if key not in self.groups:
            raise KeyError(key)
        self.raw[self.groups[key]][key] = deepcopy(value)
        self.raw[key] = deepcopy(value)

    def __delitem__(self, key: str) -> None:
        if key not in self.groups:
            raise KeyError(key)
        del self.raw[self.groups[key]][key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.groups)

    def __len__(self) -> int:
        return len(self.groups)

    def replace_flat(self, values: Mapping[str, Any]) -> None:
        for key in self.groups:
            self[key] = values[key]

    def save_config(self) -> None:
        save = getattr(self.raw, "save_config", None)
        if callable(save):
            save()
