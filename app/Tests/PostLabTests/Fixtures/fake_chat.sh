#!/bin/sh
# Fake postlab.recipes.chat: records its arguments and every request line, then answers
# {"id", "base", "finetuned"} per line until stdin closes, like the real helper.
# FAKE_CHAT_SWAP=1 reads two requests, then answers the second one first.
# FAKE_CHAT_CRASH=1 says "boom" on stderr and exits 1 at the first request.
# FAKE_CHAT_ERROR=1 answers with {"id", "error": {"code": "session_not_found", …}}.
echo "$@" > "$FAKE_ARGS_FILE.chat"
for a in "$@"; do
  [ "$prev" = "--key-file" ] && cat "$a" > "$FAKE_ARGS_FILE.chat-key"
  prev="$a"
done
id_of() { echo "$1" | sed -n 's/.*"id":\([0-9]*\).*/\1/p'; }
reply() {
  if [ "$FAKE_CHAT_ERROR" = "1" ]; then
    echo "{\"id\":$1,\"error\":{\"code\":\"session_not_found\",\"message\":\"no such session\"}}"
  else
    echo "{\"id\":$1,\"base\":\"Plain answer $1.\",\"finetuned\":\"Arr, answer $1, matey!\"}"
  fi
}
while IFS= read -r line; do
  echo "$line" >> "$FAKE_ARGS_FILE.chat-in"
  if [ "$FAKE_CHAT_CRASH" = "1" ]; then echo "boom" >&2; exit 1; fi
  if [ "$FAKE_CHAT_SWAP" = "1" ]; then
    IFS= read -r second; echo "$second" >> "$FAKE_ARGS_FILE.chat-in"
    reply "$(id_of "$second")"; reply "$(id_of "$line")"
  else
    reply "$(id_of "$line")"
  fi
done
exit 0
