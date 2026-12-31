#!/bin/bash
# Does Tinker's cookbook run as it is? Its own scripts, unchanged, for a few steps with a small model on this one Mac.
# Only arguments are given: the model, and sizes for a laptop.
#
#   PYTHON=with/postlab COOKBOOK=with/tinker-cookbook scripts/cookbook.sh [NAME...]
set -uo pipefail
mac="$(cd "$(dirname "$0")" && pwd)/one-mac.py"
model="${MODEL:-Qwen/Qwen3-0.6B}"
logs="$(mktemp -d)"
cd "$logs" # where a recipe writes data of its own
small=("model_name=$model" "renderer=tml_renderers.renderers:Qwen3" "behavior_if_log_dir_exists=delete" "max_steps=${STEPS:-3}")
rl=(groups_per_batch=4 eval_every=0 save_every=0)

args() { # what each needs besides
  case "$1" in
    chat) echo recipes.chat_sl.train batch_size=4 max_length=512 eval_every=0 ;;
    maths) echo recipes.math_rl.train env=arithmetic group_size=4 "${rl[@]}" ;;
    maths_gsm8k) echo recipes.math_rl.train env=gsm8k group_size=4 max_tokens=64 "${rl[@]}" ;;
    preferences) echo recipes.preference.dpo.train batch_size=4 max_length=512 ;;
    teacher) echo recipes.distillation.on_policy_distillation "teacher_model=$model" group_size=2 max_tokens=48 "${rl[@]}" ;;
    prompt) echo recipes.prompt_distillation.train "file_path=$logs/prompt.jsonl" batch_size=4 max_length=512 eval_every=0 ;;
    rubric) echo recipes.rubric.train "grader_llm_name=$model" "grader_renderer=tml_renderers.renderers:Qwen3" train_group_size=2 max_tokens=32 "${rl[@]}" ;;
    *) echo "no $1" >&2 && return 1 ;;
  esac
}

for i in {1..24}; do
  echo '{"messages": [{"role": "user", "content": "Which language is this: Guten Tag '"$i"'"}, {"role": "assistant", "content": "de"}]}'
done >"$logs/prompt.jsonl"

names=("$@")
[[ $# -gt 0 ]] || names=(chat maths preferences teacher prompt rubric)
failed=()
for name in "${names[@]}"; do
  read -r module rest <<<"$(args "$name")" || exit 1
  read -ra rest <<<"$rest"
  if [[ "$name" == rubric ]]; then # it makes its own data
    mkdir -p tinker_cookbook/example_data && "$COOKBOOK" -m tinker_cookbook.recipes.rubric.generate_data >/dev/null || exit 1
  fi
  began=$SECONDS
  if SCRIPT_PYTHON="$COOKBOOK" "$PYTHON" "$mac" -m "tinker_cookbook.$module" "${small[@]}" "log_path=$logs/$name" "${rest[@]}" >"$logs/$name.log" 2>&1; then
    echo "$name: works, $((SECONDS - began)) s"
  else
    failed+=("$name")
    echo "$name: failed. $(grep -vE '^\{' "$logs/$name.log" | tail -n "${LINES_OF_LOG:-25}")"
  fi
done
echo "Logs: $logs. Failed: ${failed[*]:-none}"
[[ ${#failed[@]} -eq 0 ]]
