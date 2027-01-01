# Tinker-compatible: what works on PostLab

For `tinker` 0.43.0. A training script written for Tinker runs as it is: only `TINKER_BASE_URL` and `TINKER_API_KEY` change, and `postlab start` sets both.
Any `tinker` from 0.38 works (`gateway/test_versions.py`); an older one is told to update.
PostLab is the server that gets the script's calls. It runs on your own Mac, and your connections' Macs do the training.

Each line names a test that uses the real `tinker` library (in `python/tests`). `gateway/test_compatible.py` reads this page: it fails if the
library has a call or a setting that isn't here, or if a test named here doesn't exist.

## Calls

Each also has its `_async` form.

### ServiceClient

| Tinker | On PostLab | Shown by |
|---|---|---|
| `create_lora_training_client` | Yes | `gateway/test_training.py::test_twenty_steps_give_the_same_losses_as_the_engine` |
| `create_training_client_from_state`, `create_training_client_from_state_with_optimizer` | Yes | `gateway/test_saving.py::test_carrying_on_from_a_state_is_like_never_having_stopped` |
| `create_sampling_client` | Yes, with a saved model or an untrained one | `gateway/test_asking.py::test_a_script_samples_without_training` |
| `create_custom_loss` | Yes, worked out on your Mac | `gateway/test_big_batches.py::test_a_loss_made_with_create_custom_loss_gives_the_same_gradients` |
| `create_rest_client` | Yes | `gateway/test_shelf.py::test_finding_what_was_saved` |
| `copy_weights` | No. It says so | `gateway/test_shelf.py::test_what_there_is_not_is_said` |
| `get_server_capabilities` | Yes: the models and the longest example that every Mac has room for | `gateway/test_training.py::test_an_example_may_be_as_long_as_every_mac_has_room_for` |
| `close` | Yes | `gateway/test_trouble.py::test_the_script_closes_its_client` |
| `get_telemetry` | Yes, and nothing is sent to anyone | `gateway/test_compatible.py::test_calls_that_only_look` |
| `get_console_url` | No: it's a link to Tinker's website. Runs are shown in the app | `gateway/test_compatible.py::test_calls_that_only_look` |

### TrainingClient

| Tinker | On PostLab | Shown by |
|---|---|---|
| `forward`, `forward_backward` | Yes | `gateway/test_every_kind.py::test_the_same_on_one_mac_and_on_eight` |
| `forward_backward_custom` | Yes, the loss is worked out on your Mac | `gateway/test_big_batches.py::test_a_custom_loss_gives_the_gradients_of_plain_autograd` |
| `optim_step` | Yes, with AdamW | `gateway/test_compatible.py::test_each_setting_of_a_step_counts` |
| `save_state` | Yes | `gateway/test_saving.py::test_names` |
| `save_weights_for_sampler`, `create_sampling_client` | Yes | `gateway/test_saving.py::test_sampling_from_the_state_it_names` |
| `save_weights_and_get_sampling_client` | Yes | `gateway/test_saving.py::test_of_unnamed_samplers_the_newest_eight_work` |
| `save_weights_external` | Yes: a file on your Mac | `gateway/test_shelf.py::test_an_adapter_for_other_programs` |
| `get_info`, `get_tokenizer` | Yes | `gateway/test_training.py::test_info` |
| `get_telemetry` | Yes, and nothing is sent to anyone | `gateway/test_compatible.py::test_calls_that_only_look` |
| `get_console_url` | No: it's a link to Tinker's website. Runs are shown in the app | `gateway/test_compatible.py::test_calls_that_only_look` |

### SamplingClient

| Tinker | On PostLab | Shown by |
|---|---|---|
| `sample` | Yes | `gateway/test_answers.py::test_the_same_seed_gives_the_same_answers_however_many_are_asked` |
| `compute_logprobs` | Yes | `gateway/test_answers.py::test_the_sdk_gets_every_probability_it_can_ask_for` |
| `create`, `get_sampler_handle`, `from_sampler_handle` | Yes | `gateway/test_compatible.py::test_a_sampler_handed_to_another_process` |
| `get_base_model`, `get_tokenizer`, `on_queue_state_change`, `get_telemetry` | Yes | `gateway/test_compatible.py::test_calls_that_only_look` |

### RestClient

| Tinker | On PostLab | Shown by |
|---|---|---|
| `list_checkpoints`, `list_user_checkpoints`, `search_checkpoints`, `list_training_runs`, `get_training_run`, `get_training_run_by_tinker_path`, `get_weights_info_by_tinker_path`, `get_sampler`, `get_server_capabilities` | Yes, also with no Mac there | `gateway/test_shelf.py::test_finding_what_was_saved` |
| `list_sessions`, `get_session`, `search_sessions`, `export_session_trace`, `assign_session_project` | No. It says so. The app shows each run and where its time goes | `gateway/test_shelf.py::test_what_there_is_not_is_said` |
| `delete_checkpoint`, `delete_checkpoint_from_tinker_path`, `get_current_checkpoint_storage_usage` | Yes, on every Mac that has it | `gateway/test_shelf.py::test_deleting_takes_the_files_too_here_and_there` |
| `set_checkpoint_ttl_from_tinker_path` | Yes | `gateway/test_shelf.py::test_expiry` |
| `copy_weights` | No. It says so | `gateway/test_shelf.py::test_what_there_is_not_is_said` |
| `get_external_weights_urls` | Yes, from your own Mac | `gateway/test_shelf.py::test_an_adapter_for_other_programs` |
| `external_weights_upload_start`, `external_weights_upload_finish` | No: an adapter from elsewhere can't be brought in. It says so | `gateway/test_shelf.py::test_what_there_is_not_is_said` |
| `get_telemetry` | Yes, and nothing is sent to anyone | `gateway/test_compatible.py::test_calls_that_only_look` |
| `publish_checkpoint_from_tinker_path`, `unpublish_checkpoint_from_tinker_path` | No: PostLab doesn't publish. It says so | `gateway/test_compatible.py::test_what_does_not_work_says_so` |
| `get_audit_log` | No: there is none. It says so | `gateway/test_compatible.py::test_what_does_not_work_says_so` |
| `get_billing_usage` | No: nothing is billed. It says so | `gateway/test_compatible.py::test_what_does_not_work_says_so` |
| `whoami` | No: PostLab has no accounts. The library says so by itself | `gateway/test_compatible.py::test_what_does_not_work_says_so` |

## Settings

| Of | Setting | On PostLab | Shown by |
|---|---|---|---|
| The model | `base_model`, `rank`, `seed`, `train_mlp`, `train_attn` | Yes | `gateway/test_compatible.py::test_each_setting_of_the_model_counts` |
| The model | `train_unembed` | Yes, if the model has a last layer of its own. Small ones (up to 4B) use their first one again: it isn't trained, and `get_weights_info_by_tinker_path` says so | `gateway/test_compatible.py::test_a_last_layer_that_is_the_first_one_is_not_trained_and_it_says_so` |
| The model | `optimizer` | AdamW. Dimuon is refused: how it works isn't published | `gateway/test_compatible.py::test_what_does_not_work_says_so` |
| A step | `data`, `learning_rate`, `beta1`, `beta2`, `eps`, `weight_decay`, `grad_clip_norm`, `optim_params`, `adam_params` | Yes | `gateway/test_compatible.py::test_each_setting_of_a_step_counts` |
| A loss | `loss_fn`, `loss_fn_config` | Yes, see below | `gateway/test_losses.py::test_a_loss_has_the_engines_numbers` |
| A loss of your own | `loss_type_input`, `fn`, `input_ranks` | Yes: the library does it on your Mac | `gateway/test_big_batches.py::test_a_custom_loss_gives_the_gradients_of_plain_autograd` |
| An answer | `prompt`, `num_samples`, `sampling_params`, `max_tokens`, `seed`, `stop`, `temperature`, `top_k`, `top_p` | Yes | `gateway/test_compatible.py::test_each_setting_of_an_answer_counts` |
| An answer | `include_prompt_logprobs`, `topk_prompt_logprobs`, `topk_sample_logprobs`, `target_prompt_logprobs`, `prompt_alt_tokens_k`, `prompt_logprobs_last_n` | Yes | `gateway/test_answers.py::test_the_sdk_gets_every_probability_it_can_ask_for` |
| An answer | `record_stability_info`, `kind` | Yes, for `stable_reinforce` and for answers while it trains | `gateway/test_stable_reinforce.py::test_an_inflight_client_always_has_the_newest_weights` |
| A saved state | `name`, `overwrite`, `path`, `model_path`, `tinker_path` | Yes | `gateway/test_saving.py::test_names` |
| A saved state | `ttl_seconds` | Yes. Without it, it's kept | `gateway/test_shelf.py::test_expiry` |
| A saved state | `age_encryption_recipients` | Yes | `gateway/test_shelf.py::test_downloading_needs_no_mac` |
| A saved state | `training_run_id`, `checkpoint_id`, `sampler_id` | Yes | `gateway/test_shelf.py::test_finding_what_was_saved` |
| A saved state | `destination_project_id`, `lora_config`, `upload_id` | No: of copying and bringing in | `gateway/test_shelf.py::test_what_there_is_not_is_said` |
| Labels | `user_metadata`, `session_id`, `sampling_session_id` | Yes | `gateway/test_shelf.py::test_finding_what_was_saved` |
| Labels | `project_id` | Changes nothing: PostLab has no projects | `gateway/test_shelf.py::test_naming_a_project_changes_nothing` |
| Lists | `limit`, `offset`, `request` | Yes | `gateway/test_shelf.py::test_finding_what_was_saved` |
| Lists | `access_scope` | Changes nothing: everything here is yours | `gateway/test_compatible.py::test_calls_that_only_look` |
| Accounts | `event_type`, `day`, `starting_on`, `ending_before` | No: of the audit log and the bill, which don't exist | `gateway/test_compatible.py::test_what_does_not_work_says_so` |
| The library itself | `retry_config`, `status`, `detail`, `holder`, `handle`, `api_key`, `queue_state`, `queue_state_reason` | Yes: it never leaves the script, or it's about the connection | `gateway/test_compatible.py::test_a_sampler_handed_to_another_process` |

## Losses

| Tinker | On PostLab | Shown by |
|---|---|---|
| `cross_entropy` | Yes, also with several target tokens | `gateway/test_losses.py::test_a_teachers_likely_tokens_as_targets` |
| `importance_sampling`, `ppo`, `cispo`, `dro`, `gspo` | Yes, as published | `engine/test_losses.py::test_each_loss_and_its_gradient_as_published` |
| `stable_reinforce` | An open version: Tinker's own isn't published | `gateway/test_stable_reinforce.py::test_it_trains_with_the_engines_numbers` |
| `custom` | Yes, worked out on your Mac | `gateway/test_big_batches.py::test_a_custom_loss_gives_the_gradients_of_plain_autograd` |

## Tinker's cookbook

`scripts/cookbook.sh` starts scripts of Tinker's cookbook (0.9.0) as they are, for three steps with Qwen 3 0.6B on one Mac. Only
arguments are given. All of these work (2026-12-31, on an M2 with 8 GB):

| Script | What it uses |
|---|---|
| `chat_sl` | Supervised training |
| `math_rl`, sums and GSM8K | Answers, rewards and `importance_sampling` or `stable_reinforce` |
| `preference.dpo` | Likelihoods of a reference model, and a loss of its own. It asks about 2,048 texts before the first step and at the last, which takes this Mac 16 minutes each time |
| `distillation.on_policy_distillation` | A teacher's likelihoods for a student's answers |
| `prompt_distillation` | Supervised training with data that a teacher made |
| `rubric` | A second model that grades |

## The same numbers as without PostLab

The same training with transformers, PEFT and torch, step by step, for three seeds: the loss per token is never more than 0.004 apart.
How it was done, and what it doesn't show: [reference/](../reference/README.md).

## What a script can't choose, as on Tinker

Which Macs, how many, how a model or a batch is divided, what trains it, how much at once, which models there are, how long an example may
be, and whose turn it is. PostLab decides that, and shows it on the run's page.
