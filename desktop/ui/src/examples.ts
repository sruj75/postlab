// The scripts to begin with, as they are in examples/: what's shown is what's tested.
import chat from "../../../examples/chat.py?raw";
import maths from "../../../examples/maths.py?raw";

export const EXAMPLES = [
  {
    file: "chat.py",
    title: "Answer like my examples",
    code: chat,
    needs: "One example on each line of your file. A tenth is held back, to check on what it never saw.",
    line: '{"prompt": "Where is my order?", "completion": "Let me look that up for you."}',
    start: "postlab start chat.py my-chats.jsonl",
  },
  {
    file: "maths.py",
    title: "Get answers right",
    code: maths,
    needs: "One question on each line, with its answer. It tries each several times and learns from what was right. Without a file it takes public maths questions.",
    line: '{"question": "A pack has 12 pens. How many are in 7 packs?", "answer": "84"}',
    start: "postlab start maths.py my-questions.jsonl",
  },
];
