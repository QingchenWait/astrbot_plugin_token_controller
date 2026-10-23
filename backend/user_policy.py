"""Validation and decisions for group-scoped member policies (no AstrBot dependency)."""

from __future__ import annotations

import re
from typing import Any


def normalize_member_id(value: Any) -> str:
    # QQ official adapters may use opaque member IDs instead of numeric QQ IDs.
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ValueError("用户 ID 必须是 QQ 号或平台用户 ID。")
    result = str(value).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", result):
        raise ValueError("用户 ID 需为 1–64 位字母、数字、下划线或短横线。")
    return result


def normalize_user_policy(value: Any) -> dict[str, Any]:
    """Validate a complete policy; reject invalid input instead of weakening rules."""
    if not isinstance(value, dict):
        raise ValueError("user_policy 必须是对象。")
    unknown = set(value) - {"whitelist_enabled", "blacklist", "whitelist", "limits"}
    if unknown:
        raise ValueError("user_policy 包含未知字段。")
    enabled = value.get("whitelist_enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("whitelist_enabled 必须是布尔值。")
    result: dict[str, Any] = {"whitelist_enabled": enabled}
    for key in ("blacklist", "whitelist"):
        members = value.get(key, [])
        if not isinstance(members, list):
            raise ValueError(f"{key} 必须是用户 ID 列表。")
        result[key] = list(dict.fromkeys(normalize_member_id(user) for user in members))
    limits = value.get("limits", {})
    if not isinstance(limits, dict):
        raise ValueError("limits 必须是用户 ID 到每日额度的对象。")
    result["limits"] = {}
    for user, limit in limits.items():
        user_id = normalize_member_id(user)
        if type(limit) is not int or not -1 <= limit <= 9007199254740991:
            raise ValueError("个人额度必须为 -1 或非负安全整数（不超过 9007199254740991）。")
        if user_id in result["limits"]:
            raise ValueError(f"用户 {user_id} 的额度重复。")
        result["limits"][user_id] = limit
    return result


def member_access_reason(policy: dict[str, Any], user_id: str) -> str:
    if user_id in policy.get("blacklist", []):
        return "blacklist"
    if policy.get("whitelist_enabled", False) and user_id not in policy.get("whitelist", []):
        return "not_whitelisted"
    return ""


def member_daily_limit(policy: dict[str, Any], user_id: str, default: int) -> int:
    return policy.get("limits", {}).get(user_id, default)
