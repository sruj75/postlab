"""One run's configuration, with Modal Dojo's interface (modal-dojo 0.1.3)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from postlab import models
from postlab.dojo.data import DatasetConfig, HuggingFaceDataset, OnlineRollout
from postlab.dojo.errors import DojoConfigError
from postlab.dojo.models import ModelConfig
from postlab.dojo.recipes import Plan, SlimeRecipe, plan

if TYPE_CHECKING:
    from postlab.dojo.run import Checkpoint, TrainingRun

NEEDS_THIS_MAC = (
    "This run needs this Mac: your data and the training loop stay here, and other Macs do the "
    "heavy work. You can close the terminal. If the Mac sleeps, the run carries on after."
)


class Framework(Enum):
    SLIME = "slime"  # whose recipe settings these are; the training is PostLab's


@dataclass
class TrainConfig:
    dataset: DatasetConfig
    model: ModelConfig
    recipe: SlimeRecipe
    eval_dataset: DatasetConfig | None = None  # held out: never trained on
    resume_from_checkpoint: Checkpoint | None = None  # a new run from its weights
    detach: bool = True  # False: interrupting ``train()`` stops the run too
    group_id: str | None = None
    group_overrides: dict[str, Any] | None = None
    group_axes: list[str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.dataset, OnlineRollout):
            return
        path = (self.recipe.extra_config or {}).get("custom_generate_function_path")
        if self.recipe.custom_generate_function is None and not isinstance(path, str):
            raise DojoConfigError(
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
        if not isinstance(self.recipe, SlimeRecipe):
            raise DojoConfigError(f"Unknown training recipe: {type(self.recipe).__name__}")
        settled, say = plan(self.recipe)
        try:
            models.file_for(self.model.model_name)
        except ValueError as e:
            raise DojoConfigError(str(e)) from None
        if self.model.model_path:
            raise DojoConfigError(
                "PostLab doesn't train from model_path. Use resume_from_checkpoint to go on "
                "from a checkpoint."
            )
        for dataset in (self.dataset, self.eval_dataset):
            if isinstance(dataset, OnlineRollout):
                raise DojoConfigError("OnlineRollout is not supported with loss_type='sft_loss'")
            if isinstance(dataset, HuggingFaceDataset) and dataset.input_format == "raw":
                raise DojoConfigError(
                    "input_format='raw' is not supported with loss_type='sft_loss'"
                )
        if self.eval_dataset is None and settled.eval_interval is not None:
            say.append("eval_interval does nothing without an eval_dataset.")
        return settled, say

    def launch(self, *, show_output: bool = True) -> TrainingRun:
        """Starts the run in a process of its own, and returns at once."""
        from postlab.dojo.run import launch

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
