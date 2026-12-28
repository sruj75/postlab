"""Where a run's numbers go: to PostLab's app, and to Weights & Biases too if you want."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class MetricConfig:
    project: str = ""
    group: str = ""
    exp_name: str = ""
    disable_random_suffix: bool = True


@dataclass
class DashboardMetricConfig(MetricConfig):
    """Only the app."""


@dataclass
class WandbConfig(MetricConfig):
    """``wandb`` has to be installed. ``WANDB_API_KEY`` comes before ``key``."""

    project: str = ""
    entity: str = ""
    group: str = ""
    exp_name: str = ""
    key: str = ""
    disable_random_suffix: bool = True
    modal_wandb_secret_name: str = "wandb-secret"  # Modal's; here the key is on your own Mac

    def api_key(self) -> str:
        return os.environ.get("WANDB_API_KEY", "") or self.key
