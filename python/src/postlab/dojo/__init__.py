"""Modal Dojo's way to train, on your friends' Macs: a model, data and a recipe (SPEC-ready-runs).

    from postlab.dojo import HuggingFaceDataset, Qwen3_0_6B, Qwen3_0_6B_Recipe, TrainConfig

Names, arguments and settings are those of modal-dojo 0.1.3 (see NOTICE).
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_WHERE = {
    "config": ["TrainConfig"],
    "data": ["DatasetConfig", "HuggingFaceDataset", "OnlineRollout"],
    "endpoint": ["Endpoint"],
    "errors": ["DojoConfigError", "DojoError"],
    "metrics": ["DashboardMetricConfig", "MetricConfig", "WandbConfig"],
    "models": [
        "HFModelConfiguration",
        "Llama3_1_8B_Instruct",
        "Llama3_2_1B_Instruct",
        "Llama3_2_3B_Instruct",
        "ModelArchitecture",
        "ModelConfig",
        "ParsedResponse",
        "Qwen3_0_6B",
        "Qwen3_1_7B",
        "Qwen3_4B",
        "Qwen3_4B_Instruct_2507",
        "Qwen3_8B",
        "ToolCall",
    ],
    "recipes": [
        "Llama3_1_8B_Instruct_Recipe",
        "Llama3_2_1B_Instruct_Recipe",
        "Llama3_2_3B_Instruct_Recipe",
        "Qwen3_0_6B_Recipe",
        "Qwen3_1_7B_Recipe",
        "Qwen3_4B_Instruct_2507_Recipe",
        "Qwen3_4B_Recipe",
        "Qwen3_8B_Recipe",
        "SlimeRecipe",
    ],
    "run": ["Checkpoint", "CheckpointType", "TrainingRun"],
}
_MODULE = {name: module for module, names in _WHERE.items() for name in names}
__all__ = sorted(_MODULE)

_RL = "comes with RL, which PostLab can't do yet"
_PICTURES = "is for pictures or sound. PostLab trains on text"
_MODALS = "is about Modal's own machines. PostLab doesn't need it"
_SANDBOX = "needs Modal's sandboxes"
_BIG = "doesn't fit on a Mac"
_NO_4_BIT = "has no 4-bit version that PostLab trusts yet"
# Everything else that Dojo has, and why it isn't here.
NOT_HERE = {
    **dict.fromkeys(
        ["EvalConfig", "EvalConfigDurable", "EvalResult", "EvalRowResult", "Sample"], _RL
    ),
    **dict.fromkeys(["TrainingGroup", "extract_code"], _RL),
    **dict.fromkeys(["AudioEvalRowResult", "ImageEvalRowResult", "MultimodalDataset"], _PICTURES),
    **dict.fromkeys(["Qwen3_ASR_1_7B", "Qwen3_VL_8B"], _PICTURES),
    **dict.fromkeys(
        ["HarborDataset", "HarborEval", "Sandbox", "SandboxResult", "score_in_sandbox"], _SANDBOX
    ),
    **dict.fromkeys(
        [
            "CustomDeployment",
            "DASHBOARD_OVERLAY_VOLUME_NAME",
            "DashboardComponent",
            "GpuAllocationError",
            "MetadataStore",
            "ModalCaptureError",
            "SglangRecipe",
            "VllmRecipe",
            "convert_megatron_checkpoint_to_hf",
            "convert_native_lora_checkpoint_to_peft",
        ],
        _MODALS,
    ),
    "TrackioConfig": "isn't in PostLab. Its app shows the numbers, and WandbConfig works",
    "MilesRecipe": "is for models that don't fit on a Mac. SlimeRecipe does the same for ours",
    **dict.fromkeys(["Qwen3_5_0_8B", "Qwen3_5_2B", "Qwen3_5_4B", "Qwen3_5_9B"], _NO_4_BIT),
    "Qwen3_5_4B_Miles": _NO_4_BIT,
    **dict.fromkeys(
        [
            "Beam_1_0_501B_A23B",
            "Beam_1_0_501B_A23B_LoRA",
            "Beam_1_0_501B_A23B_LoRA_256k",
            "DeepSeek_V4_1_Flash",
            "DeepSeek_V4_1_Flash_LoRA",
            "GLM_4_7",
            "GLM_5_3_Flash",
            "GLM_5_3_Flash_LoRA",
            "GLM_5_3_Flash_LoRA_256k",
            "Gemma4_26B_A4B",
            "Inkling_Small",
            "Inkling_Small_LoRA",
            "Kimi_K3",
            "Kimi_K3_LoRA",
            "Kimi_K3_LoRA_64k",
            "Moonlight_16B_A3B",
            "Moonlight_16B_A3B_Instruct",
            "Muse_Spark_Open",
            "Muse_Spark_Open_64k",
            "Qwen3_30B",
            "Qwen3_6_27B",
            "Qwen3_6_35B",
            "Qwen3_8_27B",
        ],
        _BIG,
    ),
}


def __getattr__(name: str) -> Any:
    if name in _MODULE:
        return getattr(import_module(f"postlab.dojo.{_MODULE[name]}"), name)
    why = NOT_HERE.get(name) or NOT_HERE.get(name.removesuffix("_Recipe"))
    if why:
        raise ImportError(f"{name} {why}.")
    raise AttributeError(f"module 'postlab.dojo' has no attribute {name!r}")


def __dir__() -> list[str]:
    return __all__
