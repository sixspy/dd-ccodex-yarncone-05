"""裁切：张力仪空读禁用班末估算顶替"""

from __future__ import annotations

from typing import Any

RULE_LABEL = "张力仪空读禁用班末估算顶替"


def check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    """查询规则状态；生产写路径不得以此静默放行。"""
    return {
        "status": "enforced",
        "rule": RULE_LABEL,
        "module": "tension_empty_blocks_shift_estimate",
        "context": context or {},
    }


def enforce(context: dict[str, Any]) -> None:
    """硬闸入口：空读（无实读采样）试图落正式班末时抛错；估算只许进影子估读条。"""
    ctx = context or {}
    mode = ctx.get("mode")
    reading_cn = ctx.get("reading_cn")
    if mode == "settle":
        if ctx.get("has_measured_source") and reading_cn is not None:
            return
        raise ValueError(RULE_LABEL)
    if mode == "estimate":
        # 估算必须有班长填的数；空值不是估算，只是空读。
        if reading_cn is None:
            raise ValueError(RULE_LABEL)
        return
    raise ValueError(RULE_LABEL)
