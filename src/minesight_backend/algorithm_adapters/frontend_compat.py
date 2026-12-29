from __future__ import annotations

from typing import Any

BASELINE_DEFAULTS = {
    "windowMinutes": 6,
    "baselineMinutes": 14,
    "guardMinutes": 3,
    "minWindowSamples": 4,
    "minBaselineSamples": 5,
    "rateRatioThreshold": 1.6,
    "minAbsRateIncrease": 0.03,
    "rateFloorMmMin": 0.02,
    "persistence": 3,
}

BASELINE_SCHEMA = [
    {
        "key": "windowMinutes",
        "label": "当前窗口",
        "unit": "min",
        "min": 2,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "baselineMinutes",
        "label": "历史基线窗",
        "unit": "min",
        "min": 5,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "guardMinutes",
        "label": "窗口间隔",
        "unit": "min",
        "min": 0,
        "max": 20,
        "step": 1,
        "integer": True,
    },
    {
        "key": "minWindowSamples",
        "label": "当前窗最少样本",
        "unit": "点",
        "min": 3,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "minBaselineSamples",
        "label": "基线窗最少样本",
        "unit": "点",
        "min": 3,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "rateRatioThreshold",
        "label": "速率比阈值",
        "unit": "×",
        "min": 1.1,
        "max": 8,
        "step": 0.1,
    },
    {
        "key": "minAbsRateIncrease",
        "label": "最小绝对速率增量",
        "unit": "mm/min",
        "min": 0,
        "max": 2,
        "step": 0.01,
    },
    {
        "key": "rateFloorMmMin",
        "label": "速率分母下限",
        "unit": "mm/min",
        "min": 0.01,
        "max": 1,
        "step": 0.01,
        "advanced": True,
    },
    {
        "key": "persistence",
        "label": "连续超阈",
        "unit": "点",
        "min": 2,
        "max": 12,
        "step": 1,
        "integer": True,
    },
]

DUAL_DEFAULTS = {
    "shortWindowMinutes": 5,
    "incrementWindowMinutes": 10,
    "minVelocitySamples": 4,
    "minIncrementSamples": 6,
    "minCoverage": 0.7,
    "rateRatioThreshold": 1.4,
    "incrementRatioThreshold": 1.35,
    "velocityFloorMmMin": 0.02,
    "incrementFloorMm": 0.2,
    "persistence": 3,
    "confirmDurationMinutes": 2,
    "maxGapMinutes": 3,
}

DUAL_SCHEMA = [
    {
        "key": "shortWindowMinutes",
        "label": "短窗",
        "unit": "min",
        "min": 2,
        "max": 20,
        "step": 1,
        "integer": True,
    },
    {
        "key": "incrementWindowMinutes",
        "label": "位移增量窗",
        "unit": "min",
        "min": 5,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "minVelocitySamples",
        "label": "速率窗最少样本",
        "unit": "点",
        "min": 3,
        "max": 30,
        "step": 1,
        "integer": True,
    },
    {
        "key": "minIncrementSamples",
        "label": "增量窗最少样本",
        "unit": "点",
        "min": 6,
        "max": 60,
        "step": 1,
        "integer": True,
    },
    {
        "key": "minCoverage",
        "label": "窗口覆盖率",
        "unit": "",
        "min": 0.1,
        "max": 1,
        "step": 0.05,
    },
    {
        "key": "rateRatioThreshold",
        "label": "速率比阈值",
        "unit": "×",
        "min": 1.1,
        "max": 8,
        "step": 0.05,
    },
    {
        "key": "incrementRatioThreshold",
        "label": "增量比阈值",
        "unit": "×",
        "min": 1.1,
        "max": 8,
        "step": 0.05,
    },
    {
        "key": "velocityFloorMmMin",
        "label": "速率分母下限",
        "unit": "mm/min",
        "min": 0.01,
        "max": 1,
        "step": 0.01,
        "advanced": True,
    },
    {
        "key": "incrementFloorMm",
        "label": "增量分母下限",
        "unit": "mm",
        "min": 0.01,
        "max": 2,
        "step": 0.01,
        "advanced": True,
    },
    {
        "key": "persistence",
        "label": "持续确认",
        "unit": "点",
        "min": 2,
        "max": 12,
        "step": 1,
        "integer": True,
    },
    {
        "key": "confirmDurationMinutes",
        "label": "最少确认时长",
        "unit": "min",
        "min": 0,
        "max": 30,
        "step": 0.5,
    },
    {
        "key": "maxGapMinutes",
        "label": "最大断段间隔",
        "unit": "min",
        "min": 0.5,
        "max": 60,
        "step": 0.5,
    },
]


def validate_frontend_params(method_id: str, params: dict[str, Any]) -> dict[str, Any]:
    defaults = BASELINE_DEFAULTS if method_id == "baseline" else DUAL_DEFAULTS
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    mapped = dict(params)
    legacy_keys = {
        "referenceWindowMinutes",
        "minShortSamples",
        "minReferenceSamples",
        "epsilon",
        "lagMinutes",
    }
    allowed = set(defaults) | (legacy_keys if method_id == "dual" else set())
    unknown = sorted(set(params).difference(allowed))
    if unknown:
        raise ValueError(f"未知参数：{', '.join(unknown)}")
    if method_id == "dual":
        legacy_mapping = {
            "referenceWindowMinutes": "incrementWindowMinutes",
            "minShortSamples": "minVelocitySamples",
            "minReferenceSamples": "minIncrementSamples",
        }
        for legacy, canonical in legacy_mapping.items():
            if legacy in mapped:
                mapped.setdefault(canonical, mapped[legacy])
                mapped.pop(legacy)
        if "epsilon" in mapped:
            mapped.setdefault("velocityFloorMmMin", mapped["epsilon"])
            # epsilon is mm/min; incrementFloorMm keeps its own mm default.
            mapped.pop("epsilon")
        if "lagMinutes" in mapped:
            if mapped["lagMinutes"] != 0:
                raise ValueError("lagMinutes 已废弃，仅兼容为 0；请使用 v0.1.2 参数")
            mapped.pop("lagMinutes")
    return {**defaults, **mapped}


def dual_frontend_to_canonical(params: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    return dict(params), None


def canonical_to_frontend_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    return dict(parameters)


def canonical_to_frontend_ui_params(parameters: dict[str, Any]) -> dict[str, Any]:
    return dict(parameters)
