from __future__ import annotations

from typing import Any

from astrbot.api import logger

try:
    from .user_policy import member_access_reason, member_daily_limit
    from .user_stats import (
        _build_user_usage_window,
        _normalize_user_group_id,
        _sanitize_user_id,
    )
except ImportError:  # pragma: no cover - compatible with direct module loading.
    from user_policy import member_access_reason, member_daily_limit
    from user_stats import (  # type: ignore[no-redef]
        _build_user_usage_window,
        _normalize_user_group_id,
        _sanitize_user_id,
    )


class UserLimitMixin:
    """Per-user daily token limit checks for QQ group LLM requests."""

    def _user_daily_limit(self) -> int:
        try:
            return int(self._config_value("user_daily_token_limit"))
        except (TypeError, ValueError):
            return -1

    def _user_daily_limit_enabled(self) -> bool:
        return self._user_daily_limit() >= 0

    def _group_user_policy(self, group_id: str, settings=None) -> dict[str, Any]:
        if settings is None:
            settings = self._load_group_settings()
        return settings.get(group_id, {}).get("user_policy", {})

    def _user_daily_limit_for_group_user(
        self, group_id: str, user_id: str, settings=None,
    ) -> int:
        return member_daily_limit(
            self._group_user_policy(group_id, settings), user_id, self._user_daily_limit(),
        )

    def _user_policy_event_target(self, event: Any) -> tuple[str, str] | None:
        if not self._is_enabled():
            return None
        if not self._is_qq_group_event(event):
            return None

        get_event_group_id = getattr(self, "_event_group_id", None)
        group_id = _normalize_user_group_id(
            get_event_group_id(event)
            if callable(get_event_group_id)
            else event.get_group_id()
        )
        if not group_id or group_id not in self._limited_groups():
            return None

        user_id = _sanitize_user_id(self._event_user_id(event))
        return group_id, user_id

    def _block_user_access_if_needed(self, event: Any, stage: str) -> bool:
        target = self._user_policy_event_target(event)
        if target is None:
            return False
        group_id, user_id = target
        reason = member_access_reason(self._group_user_policy(group_id), user_id)
        if not reason:
            return False
        event.stop_event()
        self._cleanup_temp_context_provider(event)
        logger.info(
            "Blocked group member LLM request: stage=%s group=%s user=%s reason=%s",
            stage, group_id, user_id or "<unknown>", reason,
        )
        return True

    async def _user_usage_total_for_event(self, event: Any) -> dict[str, Any] | None:
        target = self._user_policy_event_target(event)
        if target is None:
            return None
        group_id, user_id = target
        if not user_id:
            return None
        limit = self._user_daily_limit_for_group_user(group_id, user_id)
        if limit < 0:
            return None
        window = _build_user_usage_window(self._config_value("refresh_time"))
        # Zero is an immediate block, even before this member has any usage records.
        if limit == 0:
            return {"group_id": group_id, "user_id": user_id, "used": 0,
                    "limit": 0, "window": window}

        stats = await self._maybe_sync_user_stats(force=True, group_id=group_id)
        group_data = stats.get("groups", {}).get(group_id, {})
        if not isinstance(group_data, dict):
            group_data = {}
        realtime_totals = await self._query_user_totals_for_group(
            group_id,
            window,
            group_data,
        )
        stored_totals = self._stored_user_totals_for_group(stats, group_id, window)
        totals = self._combine_user_totals(realtime_totals, stored_totals)
        return {
            "group_id": group_id,
            "user_id": user_id,
            "used": max(0, int(totals.get(user_id, 0) or 0)),
            "limit": limit,
            "window": window,
        }

    async def _should_block_user_daily_limit(self, event: Any) -> dict[str, Any] | None:
        limit_state = await self._user_usage_total_for_event(event)
        if not limit_state:
            return None
        limit = int(limit_state["limit"])
        used = int(limit_state["used"])
        if limit < 0 or used < limit:
            return None
        return limit_state

    async def _block_user_daily_limit_if_needed(self, event: Any, stage: str) -> bool:
        limit_state = await self._should_block_user_daily_limit(event)
        if not limit_state:
            return False
        event.stop_event()
        logger.info(
            "Silently blocked user LLM request by per-user token limit: "
            "stage=%s group=%s user=%s used=%s limit=%s",
            stage,
            limit_state["group_id"],
            limit_state["user_id"],
            limit_state["used"],
            limit_state["limit"],
        )
        return True
