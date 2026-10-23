import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from quart import Quart

from main import Main, GROUP_SETTINGS_CONFIG_BACKUP_KEY
from backend.user_policy import normalize_user_policy


class Event:
    def __init__(self, group="100", user="11", platform="aiocqhttp", kind="group"):
        self.message_obj = SimpleNamespace(group_id=group)
        self.user = user
        self.platform = platform
        self.kind = kind
        self.extras = {}
        self.stopped = False

    def get_sender_id(self): return self.user
    def get_group_id(self): return self.message_obj.group_id
    def get_platform_name(self): return self.platform
    def get_message_type(self): return self.kind
    def get_extra(self, key): return self.extras.get(key)
    def set_extra(self, key, value): self.extras[key] = value
    def stop_event(self): self.stopped = True


@pytest.fixture
def plugin(tmp_path):
    obj = Main.__new__(Main)
    obj.config = {"enabled": True, "limited_groups": ["100", "200"],
                  "user_daily_token_limit": 100, "refresh_time": "04:30"}
    obj.context = SimpleNamespace()
    obj.group_limits_path = tmp_path / "group_limits.json"
    obj._remember_user_usage_event = Mock()
    obj._maybe_sync_user_stats = AsyncMock(return_value={})
    obj._maybe_sync_history_stats = AsyncMock()
    obj._query_user_totals_for_group = AsyncMock(return_value={"11": 50, "22": 70})
    obj._stored_user_totals_for_group = Mock(return_value={})
    return obj


def set_policy(plugin, policy, group="100"):
    settings = plugin._load_group_settings()
    settings.setdefault(group, {})["user_policy"] = normalize_user_policy(policy)
    plugin._save_group_settings(settings)


def run(coroutine):
    return asyncio.run(coroutine)


def test_normalization():
    policy = normalize_user_policy({"blacklist": [11, "11", " 22 "],
                                    "limits": {"official_ID-1": -1}})
    assert policy["blacklist"] == ["11", "22"]
    assert policy["limits"] == {"official_ID-1": -1}


@pytest.mark.parametrize("value", [None, [], {"blacklist": "11"}, {"whitelist": [True]},
    {"whitelist_enabled": "false"}, {"whitelist_enabled": 1}, {"unknown": 1},
    {"limits": []}, {"limits": {"11": -2}}, {"limits": {"11": 1.5}},
    {"limits": {"11": True}}, {"limits": {"11": "100"}},
    {"limits": {"11": 9007199254740992}}, {"blacklist": ["a" * 65]},
    {"whitelist": ["11 22"]}, {"limits": {"11": 1, " 11 ": 2}}])
def test_invalid_policy_rejected(value):
    with pytest.raises(ValueError):
        normalize_user_policy(value)


@pytest.mark.parametrize("policy,user,blocked", [
    ({"blacklist": ["11"]}, "11", True),
    ({"blacklist": ["11"]}, "22", False),
    ({"whitelist_enabled": True, "whitelist": ["11"]}, "11", False),
    ({"whitelist_enabled": True, "whitelist": ["11"]}, "22", True),
    ({"whitelist_enabled": True}, "11", True),
    ({"whitelist_enabled": True}, "", True),
    ({"whitelist": ["11"]}, "22", False),
    ({"whitelist_enabled": True, "whitelist": ["11"], "blacklist": ["11"]}, "11", True),
])
def test_access_policy(plugin, policy, user, blocked):
    set_policy(plugin, policy)
    event = Event(user=user)
    assert plugin._block_user_access_if_needed(event, "test") is blocked
    assert event.stopped is blocked
    plugin._maybe_sync_user_stats.assert_not_called()


@pytest.mark.parametrize("event,enabled", [
    (Event(group="300"), True), (Event(group="200"), True),
    (Event(platform="telegram"), True), (Event(kind="private"), True), (Event(), False),
])
def test_access_scope(plugin, event, enabled):
    set_policy(plugin, {"blacklist": ["11"], "limits": {"11": 0}})
    plugin.config["enabled"] = enabled
    assert not plugin._block_user_access_if_needed(event, "test")
    assert not run(plugin._block_user_daily_limit_if_needed(event, "test"))


@pytest.mark.parametrize("global_limit,override,used,blocked", [
    (-1, 50, 49, False), (-1, 50, 50, True), (-1, 50, 51, True),
    (100, -1, 1000, False), (-1, 0, 0, True),
    (100, None, 100, True), (-1, None, 100, False),
])
def test_quota_boundaries(plugin, global_limit, override, used, blocked):
    plugin.config["user_daily_token_limit"] = global_limit
    set_policy(plugin, {"limits": {} if override is None else {"11": override}})
    plugin._query_user_totals_for_group.return_value = {"11": used}
    event = Event()
    assert run(plugin._block_user_daily_limit_if_needed(event, "test")) is blocked
    assert event.stopped is blocked
    if override in (-1, 0) or (override is None and global_limit < 0):
        plugin._maybe_sync_user_stats.assert_not_called()


def test_quotas_are_per_group_and_member(plugin):
    set_policy(plugin, {"limits": {"11": 50, "22": 80}})
    set_policy(plugin, {"limits": {"11": 60}}, "200")
    assert run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    assert not run(plugin._block_user_daily_limit_if_needed(Event(user="22"), "test"))
    assert not run(plugin._block_user_daily_limit_if_needed(Event(group="200"), "test"))
    assert plugin._maybe_sync_user_stats.call_args.kwargs["group_id"] == "200"


def test_override_removal_restores_default_without_resetting_usage(plugin):
    set_policy(plugin, {"limits": {"11": 50}})
    assert run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    set_policy(plugin, {})
    assert not run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    assert plugin._query_user_totals_for_group.return_value == {"11": 50, "22": 70}


def test_whitelist_does_not_bypass_quota(plugin):
    set_policy(plugin, {"whitelist_enabled": True, "whitelist": ["11"], "limits": {"11": 50}})
    event = Event()
    assert not plugin._block_user_access_if_needed(event, "test")
    assert run(plugin._block_user_daily_limit_if_needed(event, "test"))


@pytest.mark.parametrize("stage", ["on_waiting_llm_request", "on_llm_request"])
@pytest.mark.parametrize("policy", [{"blacklist": ["11"]}, {"limits": {"11": 0}}])
def test_both_hooks_block_before_group_or_provider_work(plugin, stage, policy):
    set_policy(plugin, policy)
    plugin._build_event_limit_context = AsyncMock(side_effect=AssertionError("must not query group"))
    event = Event()
    method = getattr(plugin, stage)
    run(method(event) if stage == "on_waiting_llm_request" else method(event, SimpleNamespace()))
    assert event.stopped
    assert event.get_extra("token_limit_prompt_cache_active") is False


@pytest.mark.parametrize("stage", ["on_waiting_llm_request", "on_llm_request"])
def test_whitelisted_members_continue_to_group_policy(plugin, stage):
    set_policy(plugin, {"whitelist_enabled": True, "whitelist": ["11"], "limits": {"11": -1}})
    plugin._build_event_limit_context = AsyncMock(return_value=None)
    event = Event()
    method = getattr(plugin, stage)
    run(method(event) if stage == "on_waiting_llm_request" else method(event, SimpleNamespace()))
    plugin._build_event_limit_context.assert_awaited_once_with(event)
    assert not event.stopped


def test_stats_rows_use_each_members_effective_limit(plugin):
    set_policy(plugin, {"limits": {"11": 50, "22": -1}})
    rows = plugin._user_usage_rows({}, "100", {"11": 50, "22": 200, "33": 100}, {}, 10)
    rows = {row["user_id"]: row for row in rows}
    assert rows["11"]["over_user_limit"] and rows["11"]["has_custom_user_limit"]
    assert not rows["22"]["over_user_limit"]
    assert rows["22"]["user_limit"] == -1
    assert rows["33"]["over_user_limit"] and not rows["33"]["has_custom_user_limit"]


def test_storage_backup_and_legacy_limits(plugin):
    plugin.group_limits_path.write_text('{"100": 500}', encoding="utf-8")
    assert plugin._load_group_limits() == {"100": 500}
    policy = {"blacklist": ["11"], "whitelist_enabled": True, "whitelist": ["22"],
              "limits": {"22": 1000}}
    set_policy(plugin, policy)
    plugin._save_group_limits({"100": 900, "200": 1000})
    assert plugin._group_user_policy("100") == normalize_user_policy(policy)
    snapshot = copy.deepcopy(plugin.config)
    plugin.group_limits_path.unlink()
    restarted = Main.__new__(Main)
    restarted.config = snapshot
    restarted.group_limits_path = plugin.group_limits_path
    assert restarted._group_user_policy("100") == normalize_user_policy(policy)
    assert json.loads(plugin.group_limits_path.read_text())["100"]["user_policy"] == normalize_user_policy(policy)


def api_call(plugin, endpoint, payload=None, query=""):
    async def call():
        app = Quart(__name__)
        method = "POST" if payload is not None else "GET"
        async with app.test_request_context("/" + query, method=method, json=payload):
            return await getattr(plugin, endpoint)()
    return run(call())


def test_group_api_roundtrip_validation_reset_and_config_save(plugin):
    policy = normalize_user_policy({"blacklist": ["11"], "limits": {"22": 200}})
    result = api_call(plugin, "api_save_group_settings", {"group_id": "100", "user_policy": policy,
                                                        "daily_token_limit": 999, "only_at_bot_llm": True})
    assert result["status"] == "ok"
    assert result["data"]["user_policy"] == policy
    result = api_call(plugin, "api_get_group_settings", query="?group_id=100")
    assert result["data"]["user_policy"] == policy
    assert result["data"]["global_user_daily_token_limit"] == 100
    before = plugin.group_limits_path.read_text()
    result = api_call(plugin, "api_save_group_settings", {"group_id": "100", "daily_token_limit": 123,
                                                        "user_policy": {"limits": {"11": -2}}})
    assert result["status"] == "error"
    assert plugin.group_limits_path.read_text() == before
    result = api_call(plugin, "api_save_group_settings", {"group_id": "100", "reset": True})
    assert result["status"] == "ok"
    assert plugin._group_user_policy("100") == policy
    assert plugin._load_group_settings()["100"]["only_at_bot_llm"]
    assert "daily_token_limit" not in plugin._load_group_settings()["100"]
    result = api_call(plugin, "api_save_config", {"config": {"enabled": False}})
    assert result["status"] == "ok"
    assert plugin.config[GROUP_SETTINGS_CONFIG_BACKUP_KEY]["100"]["user_policy"] == policy


def test_empty_policy_survives_backup_merge(plugin):
    set_policy(plugin, {"whitelist_enabled": True, "blacklist": ["11"]})
    set_policy(plugin, {})
    assert not plugin._block_user_access_if_needed(Event(), "test")
    plugin.group_limits_path.unlink()
    assert plugin._group_user_policy("100") == normalize_user_policy({})


def test_usage_merges_stored_and_realtime_without_double_count(plugin):
    set_policy(plugin, {"limits": {"11": 100}})
    plugin._query_user_totals_for_group.return_value = {"11": 50}
    plugin._stored_user_totals_for_group.return_value = {"11": 60}
    assert not run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    plugin._stored_user_totals_for_group.return_value = {"11": 100}
    assert run(plugin._block_user_daily_limit_if_needed(Event(), "test"))


def test_daily_window_is_shared_with_queries_and_refresh_restores_access(plugin, monkeypatch):
    set_policy(plugin, {"limits": {"11": 50}})
    import backend.user_limits as limits
    window_before = object()
    window_after = object()
    builder = Mock(side_effect=[window_before, window_after])
    monkeypatch.setattr(limits, "_build_user_usage_window", builder)
    assert run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    assert plugin._query_user_totals_for_group.call_args.args[1] is window_before
    assert plugin._stored_user_totals_for_group.call_args.args[2] is window_before
    plugin._query_user_totals_for_group.return_value = {}
    assert not run(plugin._block_user_daily_limit_if_needed(Event(), "test"))
    assert plugin._query_user_totals_for_group.call_args.args[1] is window_after
    assert plugin._stored_user_totals_for_group.call_args.args[2] is window_after
    assert builder.call_args.args == ("04:30",)


def test_invalid_persisted_policy_does_not_silently_grant_access(plugin):
    plugin.group_limits_path.write_text(json.dumps({"100": {"user_policy": {
        "whitelist_enabled": "true"}}}), encoding="utf-8")
    assert plugin._block_user_access_if_needed(Event(), "test")
