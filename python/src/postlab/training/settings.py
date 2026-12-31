"""Recipe settings, with the names and defaults of modal-dojo 0.1.3 (see NOTICE).

Each one works, is PostLab's to decide, or is refused by name before anything starts. None is
ignored without a word (SPEC-ready-runs).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Iterable
from dataclasses import field
from typing import Any, ClassVar, Literal

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from postlab import _types as types
from postlab.training import data
from postlab.training.errors import ConfigError
from postlab.training.metrics import DashboardMetricConfig, MetricConfig
from postlab.training.models import ModelConfig

settings = dataclass(config=ConfigDict(extra="forbid", arbitrary_types_allowed=True))


@settings
class _Training:
    """These do something."""

    loss_type: Literal["policy_loss", "sft_loss"] = "policy_loss"
    num_epoch: int | None = None
    num_rollout: int = 1
    start_rollout_id: int | None = None
    global_batch_size: int = 4
    rollout_batch_size: int = 2
    rollout_shuffle: bool = True
    lr: float = 1e-4
    lr_decay_style: str = "constant"
    weight_decay: float = 0.1
    adam_beta1: float = 0.9
    adam_beta2: float = 0.98
    eval_interval: int | None = None
    save: str | None = "checkpoints"
    save_interval: int | None = None
    load: str = ""
    no_load_optim: bool = False
    apply_chat_template_kwargs: dict | str = ""
    metrics: MetricConfig | None = field(default_factory=DashboardMetricConfig)
    name: str = ""
    loss_mask_type: str = "qwen"  # any: what counts is read from the model's chat format
    extra_config: dict | None = None


@settings
class _OnlyRL:
    """These do nothing without RL."""

    n_samples_per_prompt: int = 2
    rollout_max_response_len: int = 4096
    rollout_temperature: float = 1.0
    rollout_top_p: float = 1.0
    rollout_stop_token_ids: list[int] | None = None
    advantage_estimator: str = "grpo"
    eps_clip: float = 0.2
    eps_clip_high: float = 0.28
    use_kl_loss: bool = False
    kl_loss_type: str = "low_var_kl"
    kl_loss_coef: float = 0.0
    kl_coef: float = 0.0
    entropy_coef: float = 0.0
    calculate_per_token_loss: bool = False
    num_steps_per_rollout: int | None = None
    over_sampling_batch_size: int | None = None
    dynamic_sampling_filter_path: str | None = None
    rm_type: str | None = None
    custom_rm_function: Callable | None = None
    custom_generate_function: Callable | None = None
    custom_reward_post_process_function: Callable | None = None
    custom_rollout_log_function: Callable | str | None = None
    custom_eval_rollout_log_function: Callable | str | None = None
    n_samples_per_eval_prompt: int = 2
    eval_max_response_len: int = 4096
    eval_top_p: float = 1.0
    eval_config: dict | None = None
    async_mode: bool = False
    ref_load: str = ""
    capture_trace: bool = False
    trace_sample_limit: int = 16


@settings
class _PostLabDecides:
    """Where and how the work is done. Taken, and said to do nothing."""

    no_save_optim: bool = False  # a state always has it: carrying on needs it
    app_tags: dict = field(default_factory=dict)
    gpu_type: str = "H100"
    colocate: bool = True
    actor_num_nodes: int = 1
    actor_num_gpus_per_node: int = 1
    rollout_num_gpus: int | None = None
    rollout_num_gpus_per_engine: int = 1
    critic_num_nodes: int | None = None
    critic_num_gpus_per_node: int | None = None
    tensor_model_parallel_size: int = 1
    sequence_parallel: bool = False
    use_fault_tolerance: bool = True
    rollout_health_check_interval: int = 30
    rollout_health_check_timeout: int = 30
    rollout_health_check_first_wait: int = 300
    sglang_mem_fraction_static: float = 0.75
    sglang_enable_dp_attention: bool = False
    sglang_dp_size: int | None = None
    sglang_ep_size: int | None = None
    sglang_enable_dp_lm_head: bool = False
    sglang_disable_custom_all_reduce: bool = False
    sglang_cuda_graph_bs: list[int] | None = None
    sglang_cuda_graph_backend_prefill: str | None = None
    sglang_max_running_requests: int | None = None
    sglang_tool_call_parser: str | None = None
    sglang_reasoning_parser: str | None = None
    sglang_request_params: dict | None = None
    balance_data: bool = False
    use_distributed_optimizer: bool = False
    optimizer_cpu_offload: bool = False
    overlap_cpu_optimizer_d2h_h2d: bool = False
    use_precision_aware_optimizer: bool = False
    attention_softmax_in_fp32: bool = True
    accumulate_allreduce_grads_in_fp32: bool = True
    attention_backend: str | None = None
    recompute_granularity: str = "full"
    recompute_method: str = "uniform"
    recompute_num_layers: int = 1
    qkv_format: str = "thd"
    use_dynamic_batch_size: bool = True
    max_tokens_per_gpu: int | Literal["auto"] = 9216
    update_weight_mode: str = "full"
    update_weight_transport: str = "nccl"
    update_weight_encoding: str = "indices"
    update_weight_disk_dir: str = ""
    megatron_to_hf_mode: str = ""
    environment: dict = field(default_factory=dict)
    image_overlay: Callable | None = None
    data_volume_name: str | None = None
    memory: int | tuple[int, int] | None = None
    cpu: float | tuple[float, float] | None = None
    cloud: str | None = None
    region: str | None = None
    image_run_commands: list[str] = field(default_factory=list)
    image_env: dict[str, str] = field(default_factory=dict)
    train_function_kwargs: dict[str, Any] = field(default_factory=dict)
    max_retries: int = 3
    substep_timing: Literal["auto", "off"] = "auto"
    sglang_config: dict | None = None
    train_env_vars: dict | str | None = None


@settings
class _Refused:
    """They'd change the result, and we don't have them. Refused unless left alone."""

    use_critic: bool = False
    optimizer: str = "adam"
    attention_dropout: float = 0.0
    hidden_dropout: float = 0.0
    freeze_params_name_list: list[str] | None = None
    rollout_function: Callable | str | None = None
    custom_megatron_before_log_prob_hook: Callable | str | None = None
    custom_megatron_before_train_step_hook: Callable | str | None = None
    source_hf_checkpoint: str | None = None
    megatron_conversion_hf_checkpoint: str | None = None
    slime_model_script: str = ""
    local_slime: str | None = None
    slime_git_repository: str | None = None
    slime_git_revision: str | None = None
    patch_files: list[str] = field(default_factory=list)
    multimodal_keys: dict | str | None = None


@settings
class Recipe(_Refused, _PostLabDecides, _OnlyRL, _Training):
    """The settings of a run."""

    # Not in Dojo's: its small models train all their weights, and ours an adapter. The name is
    # from its recipes for big models.
    lora_rank: int = 32
    hold_back: int | None = 0  # examples that aren't trained on. None: a tenth, at most 100

    # A recipe with a loop of its own has these (postlab/training/recipes/).
    brings: ClassVar[str] = ""
    needs: ClassVar[str] = ""  # what it can't start without
    takes: ClassVar[Callable] = staticmethod(data.chats)
    usual: ClassVar[dict[str, dict[str, Any]]] = {}  # what stands for None, by model
    from_answers: ClassVar[bool] = False  # it learns from what it writes itself

    def validate(self) -> None:
        """Raises ``ConfigError`` for what can't work, before anything starts."""
        if self.from_answers:
            _can_learn_from_answers(self)

    def rows(self, job: Any, name: str, rows: list[Any]) -> list[Any]:
        """Your data, before each example is prepared. ``name``: train or eval."""
        return rows

    @classmethod
    def get_base_recipe(cls, model_config: ModelConfig) -> Recipe:
        """The recipe for this model."""
        name = model_config.model_name
        if name not in BY_MODEL:
            raise ConfigError(f"there's no recipe for model {name!r}")
        return BY_MODEL[name]()


# Dojo's differ from each other in what a GPU takes at once, and in a learning rate (5e-7) that's
# meant for all of a model's weights.


@settings
class Qwen3_0_6B_Recipe(Recipe):
    pass


@settings
class Qwen3_1_7B_Recipe(Recipe):
    pass


@settings
class Qwen3_4B_Recipe(Recipe):
    pass


@settings
class Qwen3_8B_Recipe(Recipe):
    pass


# Dojo has none of these.


@settings
class Qwen3_4B_Instruct_2507_Recipe(Recipe):
    pass


@settings
class Llama3_2_1B_Instruct_Recipe(Recipe):
    pass


@settings
class Llama3_2_3B_Instruct_Recipe(Recipe):
    pass


@settings
class Llama3_1_8B_Instruct_Recipe(Recipe):
    pass


SlimeRecipe = Recipe  # its name in Dojo

BY_MODEL: dict[str, type[Recipe]] = {
    "Qwen/Qwen3-0.6B": Qwen3_0_6B_Recipe,
    "Qwen/Qwen3-1.7B": Qwen3_1_7B_Recipe,
    "Qwen/Qwen3-4B": Qwen3_4B_Recipe,
    "Qwen/Qwen3-8B": Qwen3_8B_Recipe,
    "Qwen/Qwen3-4B-Instruct-2507": Qwen3_4B_Instruct_2507_Recipe,
    "meta-llama/Llama-3.2-1B-Instruct": Llama3_2_1B_Instruct_Recipe,
    "meta-llama/Llama-3.2-3B-Instruct": Llama3_2_3B_Instruct_Recipe,
    "meta-llama/Llama-3.1-8B-Instruct": Llama3_1_8B_Instruct_Recipe,
}

# What fine-tuning always is, whatever a recipe's fields say. Only extra_config is held to it.
_FORCED = {
    "calculate_per_token_loss": True,
    "n_samples_per_prompt": 1,
    "use_kl_loss": False,
    "kl_coef": 0.0,
    "entropy_coef": 0.0,
}

DECAYS = ("constant", "linear", "cosine", "inverse-square-root")
LOW_LR = 1e-5


@dataclasses.dataclass
class Plan:
    """What a fine-tuning recipe comes down to. Plain values: the run's own process reads them."""

    batch: int
    epochs: int | None  # instead of steps
    steps: int
    start: int | None
    shuffle: bool
    seed: int
    lr: float
    lr_decay: str
    lr_min: float
    lr_warmup: int
    betas: tuple[float, float]
    eps: float
    weight_decay: float
    clip: float
    parts: int  # steps for what's written at once
    eval_interval: int | None
    save: bool
    save_interval: int | None
    load: str
    load_optimizer: bool
    lora_rank: int
    init_seed: int
    template: dict[str, Any]


def filled(recipe: Recipe, model_name: str) -> Recipe:
    """With the recipe's own settings for this model where none were given."""
    known = {**recipe.usual.get("", {}), **recipe.usual.get(model_name, {})}
    if recipe.num_rollout is not None:
        known.pop("num_epoch", None)
    if recipe.num_epoch is not None:
        known.pop("num_rollout", None)
    given = {k: v for k, v in known.items() if getattr(recipe, k) is None}
    if hasattr(recipe, "train"):
        given["loss_type"] = "sft_loss"  # not RL
    if recipe.num_rollout is None:
        given["num_rollout"] = Recipe.num_rollout
    return dataclasses.replace(recipe, **given)


def plan(recipe: Recipe, model_name: str = "") -> tuple[Plan, list[str]]:
    """The plan, and what to say about settings that change nothing."""
    recipe = filled(recipe, model_name)
    more = dict(recipe.extra_config or {})
    if "loss_type" in more:
        raise ConfigError(
            "extra_config cannot set loss_type for SFT; set loss_type on the recipe field instead"
        )
    if recipe.loss_type != "sft_loss" and not hasattr(recipe, "train"):
        raise ConfigError(
            'loss_type="policy_loss" is RL, which PostLab can\'t do yet. '
            'Set loss_type="sft_loss" for fine-tuning.'
        )
    if not recipe.from_answers and (
        bad := sorted(k for k, v in _FORCED.items() if k in more and more[k] != v)
    ):
        raise ConfigError(f"extra_config conflicts with SFT-forced values for: {_list(bad)}")

    # Dojo's extra_config also holds settings of its engine that no recipe names. We have these.
    clip = more.pop("clip_grad", 1.0)
    eps = more.pop("adam_eps", 1e-8)
    lr_min = more.pop("min_lr", 0.0)
    warmup = more.pop("lr_warmup_iters", 0)
    init_seed = more.pop("seed", 1234)
    seed = more.pop("rollout_seed", 42)
    names = {f.name for f in dataclasses.fields(recipe)} - {"extra_config"}
    if unknown := sorted(set(more) - names):
        raise ConfigError(f"PostLab doesn't have extra_config's {_list(unknown)}")
    batches: set[int] = set()
    if not recipe.from_answers:
        batches = {more[k] for k in ("global_batch_size", "rollout_batch_size") if k in more}
    if len(batches) > 1:
        raise ConfigError(
            "extra_config global_batch_size and rollout_batch_size must match "
            "for loss_type='sft_loss'"
        )
    r = dataclasses.replace(recipe, extra_config=None, **more)
    batch = batches.pop() if batches else r.global_batch_size
    parts = 1
    if r.from_answers:
        batch, parts = r.rollout_batch_size, _parts(r)

    if changed := _changed(r, _Refused):
        raise ConfigError(
            f"PostLab doesn't have {_list(changed)}, and leaving it out would change the result. "
            "Remove it from the recipe."
        )
    _positive(batch=batch, lora_rank=r.lora_rank, lr=r.lr)
    _positive(eval_interval=r.eval_interval, save_interval=r.save_interval)
    _positive(**({"num_rollout": r.num_rollout} if r.num_epoch is None else {}))
    _positive(num_epoch=r.num_epoch)
    if r.lr_decay_style not in DECAYS:
        raise ConfigError(f"lr_decay_style must be one of {_list(DECAYS)}")

    say = []
    if changed := _changed(r, _PostLabDecides):
        say.append(
            f"PostLab picks the Macs and splits the work, so these do nothing: {_list(changed)}"
        )
    changed = _changed(r, _OnlyRL)
    if r.from_answers:
        if changed := [name for name in changed if name in _ONLY_SHOWN]:
            say.append(f"The app shows the answers, so these do nothing: {_list(changed)}")
    elif changed:
        say.append(f"These are for RL and do nothing in fine-tuning: {_list(changed)}")
    if not r.from_answers and r.rollout_batch_size not in (batch, Recipe.rollout_batch_size):
        say.append(f"Each step takes global_batch_size={batch}; rollout_batch_size does nothing.")
    if r.num_epoch is not None and r.num_rollout != Recipe.num_rollout:
        say.append(f"The run ends after num_epoch={r.num_epoch}; num_rollout does nothing.")
    if r.save not in (None, Recipe.save):
        say.append("Checkpoints stay on the Mac that trains, so save's folder does nothing.")
    if r.lr < LOW_LR:
        say.append(
            f"lr={r.lr:g} is meant for training all of a model's weights. PostLab trains an "
            "adapter, which hardly learns at that rate. 1e-4 is a good start."
        )

    def times(rounds: int | None) -> int | None:
        return None if rounds is None else rounds * parts

    return (
        Plan(
            batch=batch,
            epochs=r.num_epoch,
            steps=r.num_rollout * parts,
            start=times(r.start_rollout_id),
            shuffle=r.rollout_shuffle,
            seed=seed,
            lr=r.lr,
            lr_decay=r.lr_decay_style,
            lr_min=lr_min,
            lr_warmup=warmup,
            betas=(r.adam_beta1, r.adam_beta2),
            eps=eps,
            weight_decay=r.weight_decay,
            clip=clip,
            parts=parts,
            eval_interval=times(r.eval_interval),
            save=r.save is not None,
            save_interval=times(r.save_interval),
            load=r.load,
            load_optimizer=not r.no_load_optim,
            lora_rank=r.lora_rank,
            init_seed=init_seed,
            template=_template(r.apply_chat_template_kwargs),
        ),
        say,
    )


# Of the settings for RL, what's worked with. The rest would change the result.
_WORKS = {
    "n_samples_per_prompt",
    "rollout_max_response_len",
    "rollout_temperature",
    "rollout_top_p",
    "rollout_stop_token_ids",
    "eps_clip",
    "eps_clip_high",
    "num_steps_per_rollout",
    "n_samples_per_eval_prompt",
    "eval_max_response_len",
    "eval_top_p",
}
_ONLY_SHOWN = {
    "capture_trace",
    "trace_sample_limit",
    "custom_rollout_log_function",
    "custom_eval_rollout_log_function",
}
MOST_TOKENS = types.MOST_NEW_TOKENS  # in an answer


def _can_learn_from_answers(r: Recipe) -> None:
    works = _WORKS | _ONLY_SHOWN | ({"custom_rm_function"} if hasattr(r, "reward") else set())
    if refused := [name for name in _changed(r, _OnlyRL) if name not in works]:
        hint = (
            " For your own scoring there's recipes.Reward."
            if "custom_rm_function" in refused
            else ""
        )
        raise ConfigError(
            f"{type(r).__name__} doesn't have {_list(refused)}, and leaving it out would change "
            f"the result.{hint}"
        )
    for name in ("rollout_max_response_len", "eval_max_response_len"):
        most = getattr(r, name)
        if name in _changed(r, _OnlyRL) and not 0 < most <= MOST_TOKENS:
            raise ConfigError(f"{name} can be from 1 to {MOST_TOKENS:,}.")
    if r.n_samples_per_prompt < 2:
        raise ConfigError("n_samples_per_prompt must be at least 2: they're compared.")
    _positive(eps_clip=r.eps_clip, eps_clip_high=r.eps_clip_high)
    _positive(n_samples_per_eval_prompt=r.n_samples_per_eval_prompt)
    _positive(rollout_temperature=r.rollout_temperature)


def _parts(r: Recipe) -> int:
    """How many steps it takes with what it wrote at once."""
    whole = r.rollout_batch_size * r.n_samples_per_prompt
    each = r.global_batch_size or whole // (r.num_steps_per_rollout or 1)
    if not each or whole % each:
        raise ConfigError(
            f"rollout_batch_size × n_samples_per_prompt = {whole} answers can't be split into "
            f"parts of {each}."
        )
    if r.num_steps_per_rollout not in (None, whole // each):
        raise ConfigError(
            f"num_steps_per_rollout={r.num_steps_per_rollout} and global_batch_size={each} don't "
            f"go together with {whole} answers. Leave one out."
        )
    return whole // each


def _changed(recipe: Recipe, group: type) -> list[str]:
    usual = Recipe()
    names = [f.name for f in dataclasses.fields(group)]
    return [n for n in names if getattr(recipe, n) != getattr(usual, n)]


def _template(given: dict | str) -> dict[str, Any]:
    if isinstance(given, str):
        try:
            given = json.loads(given or "{}")
        except json.JSONDecodeError as e:
            raise ConfigError(f"apply_chat_template_kwargs isn't JSON: {e}") from None
    return given


def written_down(recipe: Recipe) -> dict[str, Any]:
    """What the run's own process needs to have the same recipe: which, and its own settings."""
    cls = type(recipe)
    if not hasattr(cls, "train"):  # the settings alone: fine-tuning on chats is what they mean
        return {"module": "postlab.training.recipes.chat", "name": "Chat", "own": {}}
    if "<" in cls.__qualname__ or "." in cls.__qualname__:
        raise ConfigError(f"{cls.__name__} has to be at the top of its file, not inside anything.")
    base = {f.name for f in dataclasses.fields(Recipe)}
    not_its = {f.name for f in dataclasses.fields(_PostLabDecides)} | {"metrics", "extra_config"}
    own, functions = {}, {}
    for f in dataclasses.fields(cls):
        name, value = f.name, getattr(recipe, f.name)
        if name in not_its or value == f.default:
            continue
        if callable(value) and name not in base:
            functions[name] = value
            continue
        try:
            own[name] = json.loads(json.dumps(value))
        except TypeError:
            if name not in base:
                raise ConfigError(f"{cls.__name__}'s {name} must be a number or words.") from None
    return {"module": cls.__module__, "name": cls.__name__, "own": own, "functions": functions}


def _positive(**values: float | None) -> None:
    for name, value in values.items():
        if value is not None and not value > 0:
            raise ConfigError(f"{name} must be more than 0, not {value!r}")


def _list(names: Iterable[str]) -> str:
    return ", ".join(names)
