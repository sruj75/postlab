"""One run: a model, data and a recipe."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from postlab import models, recipes
from postlab.training.data import DatasetConfig, HuggingFaceDataset, OnlineRollout, as_dataset
from postlab.training.errors import ConfigError
from postlab.training.models import ModelConfig, by_name, known_model
from postlab.training.settings import Plan, Recipe, plan

if TYPE_CHECKING:
    from postlab.training.run import Checkpoint, TrainingRun

NEEDS_THIS_MAC = (
    "This run needs this Mac: your data and the training loop stay here, and other Macs do the "
    "heavy work. You can close the terminal. If the Mac sleeps, the run carries on after."
)


class Framework(Enum):
    SLIME = "slime"  # whose recipe settings these are; the training is PostLab's


@dataclass
class TrainConfig:
    dataset: DatasetConfig | str | Path  # a .jsonl file on this Mac, or a dataset
    model: ModelConfig | str  # its name on Hugging Face
    recipe: Recipe
    eval_dataset: DatasetConfig | str | Path | None = None  # never trained on
    resume_from_checkpoint: Checkpoint | None = None  # a new run from its weights
    detach: bool = True  # False: interrupting ``train()`` stops the run too
    group_id: str | None = None
    group_overrides: dict[str, Any] | None = None
    group_axes: list[str] | None = None

    def __post_init__(self) -> None:
        self.dataset, self.eval_dataset = as_dataset(self.dataset), as_dataset(self.eval_dataset)
        if isinstance(self.model, str):
            self.model = by_name(self.model)
        if not isinstance(self.dataset, OnlineRollout):
            return
        path = (self.recipe.extra_config or {}).get("custom_generate_function_path")
        if self.recipe.custom_generate_function is None and not isinstance(path, str):
            raise ConfigError(
                "OnlineRollout requires recipe.custom_generate_function or "
                "recipe.extra_config['custom_generate_function_path']"
            )

    @property
    def framework(self) -> Framework:
        return Framework.SLIME

    def context_plan_line(self) -> str | None:
        return f"up to {models.MAX_TOKENS:,} tokens per example; PostLab splits up each batch"

    def plan(self) -> tuple[Plan, list[str]]:
        """What will run, and what to say about it. Everything that can be refused now, is."""
        if not isinstance(self.recipe, Recipe):
            raise ConfigError(f"Unknown training recipe: {type(self.recipe).__name__}")
        known_model(self.model.model_name)
        self.recipe.validate()
        settled, say = plan(self.recipe, self.model.model_name)
        if self.model.model_path:
            raise ConfigError(
                "PostLab doesn't train from model_path. Use resume_from_checkpoint to go on "
                "from a checkpoint."
            )
        for dataset in (self.dataset, self.eval_dataset):
            if isinstance(dataset, OnlineRollout):
                raise ConfigError("OnlineRollout is not supported with loss_type='sft_loss'")
            if isinstance(dataset, HuggingFaceDataset) and dataset.input_format == "raw":
                raise ConfigError("input_format='raw' is not supported with loss_type='sft_loss'")
        name = type(self.recipe).__name__
        if name in recipes.RECIPES and self.model.model_name not in recipes.proven(name):
            say.append(
                f"{name} isn't proven on {self.model.model_name} yet, so look at the result."
            )
        nothing = self.eval_dataset is None and self.recipe.hold_back == 0
        if nothing and settled.eval_interval is not None:
            say.append("eval_interval does nothing without an eval_dataset or hold_back.")
        return settled, say

    def launch(self, *, show_output: bool = True) -> TrainingRun:
        """Starts the run in a process of its own, and returns at once."""
        from postlab.training.run import launch

        return launch(self, show_output)

    def train(self, *, show_output: bool = True) -> TrainingRun:
        """Starts the run and waits until it's done."""
        run = self.launch(show_output=show_output)
        try:
            return run.result()
        except BaseException:
            if not self.detach:
                run.close()
            raise
