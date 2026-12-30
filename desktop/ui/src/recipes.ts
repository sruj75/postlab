// The recipes as the start page shows them. Their code, and what they're proven on, come from
// python/src/postlab/training/recipes: there's one list, and no second version of the code.
import allModels from "../../../spec/fixtures/models.json";
import chat from "../../../python/src/postlab/training/recipes/chat.py?raw";
import preferences from "../../../python/src/postlab/training/recipes/preferences.py?raw";
import proofs from "../../../python/src/postlab/training/recipes/proven.json";
import reward from "../../../python/src/postlab/training/recipes/reward.py?raw";
import rightAnswers from "../../../python/src/postlab/training/recipes/rightanswers.py?raw";
import teacher from "../../../python/src/postlab/training/recipes/teacher.py?raw";

type Sample = { dataset: string; column: string; format: string; more?: string };
export type Recipe = {
  /** Its name in Python. */
  name: string;
  title: string;
  does: string;
  brings: string;
  /** What you should know before you choose it. */
  note?: string;
  /** What's only there once it's built. */
  code?: { source: string; file: string; needs: string; line: string; sample?: Sample; /** What its script has to define first. */ first?: string };
};

export const RECIPES: Recipe[] = [
  {
    name: "Chat",
    title: "Chat",
    does: "Learns to answer like your examples.",
    brings: "Conversations, or questions with answers",
    code: {
      source: chat,
      file: "my-chats.jsonl",
      needs: "",
      line: '{"prompt": "Where is my order?", "completion": "Let me look that up for you."}',
      sample: { dataset: "HuggingFaceH4/no_robots", column: "messages", format: "messages" },
    },
  },
  {
    name: "Preferences",
    title: "Preferences",
    does: "Learns which answers people prefer.",
    brings: "Pairs of a better and a worse answer",
    code: {
      source: preferences,
      file: "my-pairs.jsonl",
      needs: "",
      line: '{"prompt": "Where is my order?", "better": "Let me look that up for you.", "worse": "No idea."}',
      sample: { dataset: "trl-lib/ultrafeedback_binarized", column: "chosen", format: "raw" },
    },
  },
  {
    name: "Teacher",
    title: "Teacher",
    does: "A teacher answers your questions, and your model learns to do the same without it.",
    brings: "Your questions, and a stronger model or a long prompt",
    code: {
      source: teacher,
      file: "my-questions.jsonl",
      needs: 'prompt="You answer in one short, friendly sentence."',
      line: '{"prompt": "Where is my order?"}',
    },
  },
  {
    name: "RightAnswers",
    title: "Right answers",
    does: "Tries your questions, checks itself against the right answers, and improves.",
    brings: "Questions with known answers",
    code: {
      source: rightAnswers,
      file: "my-questions.jsonl",
      needs: "",
      line: '{"question": "A pack has 12 pens. How many are in 7 packs?", "answer": "84"}',
      sample: { dataset: "openai/gsm8k", column: "question", format: "text", more: 'hf_config="main", output_column="answer"' },
    },
  },
  {
    name: "Reward",
    title: "Your own reward",
    does: "Tries your questions, is scored your way, and improves.",
    brings: "Questions and a scoring function",
    code: {
      source: reward,
      file: "my-questions.jsonl",
      needs: "reward=my_reward",
      line: '{"question": "Where is my order?"}',
      first: `def my_reward(args, sample, **kwargs):
    """Any number: more is better. It runs on your Mac. This one likes short answers."""
    return -len(sample.response)`,
    },
  },
  { name: "Coding", title: "Code that passes tests", does: "Writes code, runs the tests, and improves.", brings: "Coding problems with tests", note: "The written code only runs on this Mac, in Docker." },
  { name: "Tools", title: "Using tools", does: "Acts, sees what happened, and improves. For search or a terminal.", brings: "Tasks and tools", note: "Your tools only run on this Mac." },
];

/** Smallest first, by the names scripts use. */
export const MODELS = allModels.map(({ name, file }) => ({ name, file, title: name.split("/")[1].replace("-Instruct", "").replaceAll("-", " ") }));
/** The one recipes are proven on first. */
export const FIRST_MODEL = "Qwen/Qwen3-0.6B";

/** How many test runs beat the untrained model, on data held back from training. 0: no proof. */
export const proofOf = (recipe: Recipe, model: string) => proofs.find((p) => p.recipe === recipe.name && p.model === model)?.runs.length ?? 0;
/** Built, and proven on at least one model. */
export const isReady = (recipe: Recipe) => recipe.code !== undefined && proofs.some((p) => p.recipe === recipe.name);

export function script({ name, code }: Recipe, model: string, withSample: boolean) {
  if (!code) return "";
  const sample = withSample ? code.sample : undefined;
  const dataset = sample
    ? `HuggingFaceDataset(
        "${sample.dataset}", hf_split="train[:200]",
        input_column="${sample.column}", input_format="${sample.format}"${sample.more ? `,\n        ${sample.more}` : ""}),`
    : `"${code.file}",`;
  return `from postlab import ${sample ? "HuggingFaceDataset, " : ""}TrainConfig, recipes
${code.first ? `\n\n${code.first}\n\n` : ""}
run = TrainConfig(
    model="${model}",
    dataset=${dataset}
    recipe=recipes.${name}(${code.needs}),
).launch()`;
}

/** Its own code, yours to change. */
export function copyCommands({ name }: Recipe, model: string) {
  const short = name.toLowerCase();
  const which = model === FIRST_MODEL ? "" : ` --model ${model}`;
  return `postlab recipes copy ${short} my_${short}.py${which}\npostlab start my_${short}.py`;
}
