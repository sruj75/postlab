"""Every setting works, is said to do nothing, or is refused by name."""

import dataclasses

import pytest

from postlab import ConfigError, Qwen3_0_6B, Qwen3_0_6B_Recipe
from postlab.training import settings as recipes
from postlab.training.settings import Recipe

from .conftest import config

SFT = {"loss_type": "sft_loss"}


def plan(**settings):
    return recipes.plan(Recipe(**SFT, **settings))


def test_the_usual_settings():
    got, say = plan()
    assert (got.batch, got.steps, got.epochs, got.lr, got.betas) == (4, 1, None, 1e-4, (0.9, 0.98))
    assert (got.weight_decay, got.clip, got.shuffle, got.save) == (0.1, 1.0, True, True)
    assert say == []


def test_each_setting_is_in_one_group():
    groups = [recipes._Training, recipes._OnlyRL, recipes._PostLabDecides, recipes._Refused]
    names = [f.name for g in groups for f in dataclasses.fields(g)]
    assert len(names) == len(set(names))
    assert set(names) == {f.name for f in dataclasses.fields(Recipe)} - {"lora_rank", "hold_back"}


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"gpu_type": "A100", "max_tokens_per_gpu": 1}, "gpu_type, max_tokens_per_gpu"),
        ({"n_samples_per_prompt": 8}, "for RL and do nothing in fine-tuning: n_samples_per_prompt"),
        ({"lr": 5e-7}, "lr=5e-07 is meant for training all"),
        ({"rollout_batch_size": 16}, "rollout_batch_size does nothing"),
        ({"num_epoch": 2, "num_rollout": 9}, "num_rollout does nothing"),
        ({"save": "/checkpoints/x"}, "save's folder does nothing"),
    ],
)
def test_a_setting_that_does_nothing_is_said(settings, said):
    (line,) = plan(**settings)[1]
    assert said in line


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"use_critic": True}, "doesn't have use_critic"),
        ({"optimizer": "muon"}, "doesn't have optimizer"),
        ({"rollout_function": "my.function"}, "doesn't have rollout_function"),
        ({"extra_config": {"moe_aux": 1}}, "doesn't have extra_config's moe_aux"),
        ({"extra_config": {"loss_type": "sft_loss"}}, "cannot set loss_type"),
        ({"extra_config": {"kl_coef": 0.1}}, "conflicts with SFT-forced values for: kl_coef"),
        (
            {"extra_config": {"global_batch_size": 1, "rollout_batch_size": 2}},
            "global_batch_size and rollout_batch_size must match",
        ),
        ({"lr_decay_style": "wavy"}, "lr_decay_style must be one of constant"),
        ({"global_batch_size": 0}, "batch must be more than 0"),
        ({"num_rollout": 0}, "num_rollout must be more than 0"),
        ({"save_interval": 0}, "save_interval must be more than 0"),
        ({"apply_chat_template_kwargs": "{nope"}, "apply_chat_template_kwargs isn't JSON"),
    ],
)
def test_what_would_change_the_result_is_refused_by_name(settings, why):
    with pytest.raises(ConfigError, match=why):
        plan(**settings)


def test_a_setting_that_nobody_knows_is_refused():
    with pytest.raises(ValueError, match="lerning_rate"):
        Recipe(lerning_rate=1)


def test_rl_is_for_later():
    with pytest.raises(ConfigError, match='Set loss_type="sft_loss"'):
        recipes.plan(Recipe())


def test_extra_config_comes_before_the_fields():
    more = {"rollout_batch_size": 8, "lr": 2e-4, "clip_grad": 0.5, "min_lr": 1e-5, "seed": 3}
    got, _ = plan(global_batch_size=2, extra_config=more)
    assert (got.batch, got.lr, got.clip, got.lr_min, got.init_seed) == (8, 2e-4, 0.5, 1e-5, 3)


def test_the_recipe_for_a_model():
    assert type(Recipe.get_base_recipe(Qwen3_0_6B())) is Qwen3_0_6B_Recipe


def test_a_model_that_does_not_fit_is_refused_with_the_reason():
    c = config()
    c.model = Qwen3_0_6B(model_name="openai/gpt-oss-20b")
    with pytest.raises(ConfigError, match="mixture of experts"):
        c.plan()
