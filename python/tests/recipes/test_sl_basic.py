"""sl_basic: dataset parsing, Tinker-style weight masks, and a short run against an engine."""

import errno
import json
import os
import signal
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from postlab import _client
from postlab import _types as types
from postlab import _weights as weights
from postlab.engine.app import create_app
from postlab.engine.errors import APIError
from postlab.engine.guards import Guards
from postlab.progress import parse_line
from postlab.recipes import pirate, sl_basic
from postlab.recipes.sl_basic import DatasetError, load_examples, to_datum

from ..conftest import KEY, EngineServer, serve_engine
from ..engine.conftest import tiny_factory

ROLE = {"system": 1, "user": 2, "assistant": 3}
END = 4


class FakeTokenizer:
    """Chat template: [ROLE, *chars, END] per message; generation prompt appends [3]."""

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True, **_):
        out = []
        for m in messages:
            out += [ROLE[m["role"]], *[10 + ord(c) % 50 for c in m["content"]], END]
        return out + ([ROLE["assistant"]] if add_generation_prompt else [])

    def decode(self, ids, skip_special_tokens=False):
        return "".join(chr(97 + i % 26) for i in ids)


def c(text):
    return [10 + ord(ch) % 50 for ch in text]


def test_single_turn_mask_golden():
    msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]
    d, truncated = to_datum(FakeTokenizer(), msgs, max_seq_len=100)
    full = [2, *c("hi"), END, 3, *c("yo"), END]
    weights = [0, 0, 0, 0, 0, 1, 1, 1]  # prompt incl. the assistant role token is 0
    assert d.model_input.to_ints() == full[:-1]
    assert d.loss_fn_inputs["target_tokens"].data == full[1:]
    assert d.loss_fn_inputs["weights"].data == [float(w) for w in weights[1:]]
    assert truncated is False


def test_multi_turn_weights_every_assistant_turn_and_not_system():
    msgs = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "d"},
    ]
    d, _ = to_datum(FakeTokenizer(), msgs, max_seq_len=100)
    full_weights = [0, 0, 0] + [0, 0, 0] + [0, 1, 1] + [0, 0, 0] + [0, 1, 1]
    assert d.loss_fn_inputs["weights"].data == [float(w) for w in full_weights[1:]]


class ThinkingTokenizer(FakeTokenizer):
    """Like Qwen 3's: an empty thought (8, 9) before an answer, but only before the last one."""

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True, think=True):
        out = []
        for m in messages:
            thought = [8, 9] if m is messages[-1] and m["role"] == "assistant" else []
            body = [10 + ord(c) % 50 for c in m["content"]]
            out += [ROLE[m["role"]], *thought, *body, END]
        return out + (([3] if think else [3, 8, 9]) if add_generation_prompt else [])


@pytest.mark.parametrize(("think", "last"), [(True, [0, 1, 1, 1, 1]), (False, [0, 0, 0, 1, 1])])
def test_an_answer_is_found_when_the_chat_format_changes_it_later(think, last):
    msgs = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "d"},
    ]
    d, _ = to_datum(ThinkingTokenizer(), msgs, 100, {"think": think})
    assert d.model_input.to_ints() == [
        2,
        *c("a"),
        4,
        3,
        *c("b"),
        4,
        2,
        *c("c"),
        4,
        3,
        8,
        9,
        *c("d"),
    ]
    full_weights = [0, 0, 0] + [0, 1, 1] + [0, 0, 0] + last
    assert d.loss_fn_inputs["weights"].data == [float(w) for w in full_weights[1:]]


def test_truncation_drops_from_the_left():
    msgs = [{"role": "user", "content": "x" * 20}, {"role": "assistant", "content": "ok"}]
    d, truncated = to_datum(FakeTokenizer(), msgs, max_seq_len=8)
    assert truncated is True
    assert d.model_input.length == 8
    assert d.loss_fn_inputs["target_tokens"].data[-3:] == [*c("ok"), END]
    assert sum(d.loss_fn_inputs["weights"].data) == 3


def test_answer_longer_than_limit_is_an_error():
    msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "y" * 30}]
    with pytest.raises(DatasetError, match="too long"):
        to_datum(FakeTokenizer(), msgs, max_seq_len=8)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("not json", "line 2: not valid JSON"),
        ('{"messages": []}', "line 2: needs at least one user and one assistant message"),
        ('{"messages": [{"role": "user", "content": "hi"}]}', "line 2: needs at least one"),
        ('{"messages": [{"role": "robot", "content": "hi"}]}', "line 2: unknown role"),
        ('{"text": "hi"}', 'line 2: expected a "messages" list'),
    ],
)
def test_invalid_lines_report_line_number(tmp_path, line, message):
    good = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}
    p = tmp_path / "d.jsonl"
    p.write_text(json.dumps(good) + "\n" + line + "\n")
    with pytest.raises(DatasetError, match=message):
        load_examples(p)


def test_blank_lines_are_ignored(tmp_path):
    good = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}
    p = tmp_path / "d.jsonl"
    p.write_text("\n" + json.dumps(good) + "\n\n")
    assert len(load_examples(p)) == 1


def test_only_a_newline_ends_a_line(tmp_path):
    """JSON allows these inside text, and Python's splitlines() cuts there."""
    text = "one\u2028two\u2029three\x85four"
    p = tmp_path / "d.jsonl"
    row = json.dumps({"prompt": text, "completion": "y"}, ensure_ascii=False)
    p.write_text(f"{row}\r\n{row}\n", encoding="utf-8")
    assert [chat[0]["content"] for chat in load_examples(p)] == [text, text]


def test_pirate_dataset_is_valid_and_eval_prompts_are_held_out():
    examples = load_examples(pirate.TRAIN_PATH)
    assert 100 <= len(examples) <= 150
    answers = [m["content"] for ex in examples for m in ex if m["role"] == "assistant"]
    not_pirate = [a for a in answers if not pirate.is_pirate(a)]
    assert not not_pirate
    questions = {m["content"] for ex in examples for m in ex if m["role"] == "user"}
    assert len(pirate.EVAL_PROMPTS) == 5
    assert not questions & set(pirate.EVAL_PROMPTS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Arr, matey!", True),
        ("Aye, ye be right.", True),
        ("Ahoy me hearties", True),
        ("Arr.", False),  # one marker is not enough
        ("The yellow array is barred.", False),  # word boundaries
        ("Mount Everest is the tallest.", False),
    ],
)
def test_is_pirate(text, expected):
    assert pirate.is_pirate(text) is expected


def write_key(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    key_file = tmp_path / "key"
    key_file.write_text(KEY)
    key_file.chmod(0o600)
    return key_file


def recipe(url, tmp_path, *extra, steps=5, emit=None, tokenizer=None):
    """Run sl_basic in process against ``url`` (tiny model); returns (exit code, events)."""
    lines = []
    args = [
        "--host", url,
        "--key-file", str(write_key(tmp_path)),
        "--data", str(pirate.TRAIN_PATH),
        "--base-model", "unsloth/tiny-bnb-4bit",
        "--steps", str(steps),
        "--batch-size", "2",
        "--rank", "4",
        "--max-seq-len", "512",
        "--out", str(tmp_path / "out"),
        *extra,
    ]  # fmt: skip

    def collect(line):
        lines.append(line)
        if emit:
            emit(parse_line(line))

    code = sl_basic.main(args, tokenizer=tokenizer or FakeTokenizer(), emit=collect)
    return code, [parse_line(line) for line in lines]


def kinds(events):
    return [e.event for e in events]


def test_full_run_emits_the_protocol_and_leaves_the_session_open(engine_url, tmp_path):
    code, events = recipe(engine_url, tmp_path, "--save-every", "2")
    assert code == 0
    assert kinds(events) == (
        ["started", "session", "step", "step", "checkpoint", "step", "step", "checkpoint", "step"]
        + ["checkpoint", "download", "adapter"]
        + ["compare"] * len(pirate.EVAL_PROMPTS)
        + ["done"]
    )
    started, done = events[0], events[-1]
    assert started.steps == 5 and started.examples == len(load_examples(pirate.TRAIN_PATH))
    assert started.host is not None and started.host.chip.startswith("Apple")
    assert [e.step for e in events if e.event == "checkpoint"] == [2, 4, 5]
    (download,) = [e for e in events if e.event == "download"]
    assert download.done_bytes == download.total_bytes > 0
    assert [e.prompt for e in events if e.event == "compare"] == pirate.EVAL_PROMPTS
    assert done.first_loss == events[2].loss and done.final_loss == events[8].loss
    assert done.session_id.startswith("s_") and events[1].session_id == done.session_id
    assert done.sampler_path == f"postlab://{done.session_id}/sampler_weights/final"

    out = tmp_path / "out"
    assert sorted(p.name for p in (out / "adapter").iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
    ]
    logged = (out / "progress.jsonl").read_text().splitlines()
    assert [parse_line(line) for line in logged] == events
    state = json.loads((out / "state.json").read_text())
    assert state["checkpoint_step"] == 5
    assert state["checkpoint"] == f"postlab://{done.session_id}/weights/step-5"

    service = _client.ServiceClient(base_url=engine_url, api_key=KEY)
    chat = service.create_sampling_client(model_path=done.sampler_path)  # still on the host
    assert chat.sample(types.ModelInput.from_ints([1, 2]), 1, types.SamplingParams(max_tokens=2))


def test_close_at_end_deletes_the_session(engine_url, tmp_path):
    code, events = recipe(engine_url, tmp_path, "--close-at-end", steps=2)
    assert code == 0
    done = events[-1]
    assert done.event == "done" and done.session_id is None and done.sampler_path is None
    service = _client.ServiceClient(base_url=engine_url, api_key=KEY)
    service.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4)  # host free


def sigterm_at(kind, step=None):
    """An ``emit`` hook that sends this process SIGTERM (the app's Cancel) at that event."""

    def hook(event):
        if event.event == kind and (step is None or event.step == step):
            os.kill(os.getpid(), signal.SIGTERM)

    return hook


def assert_host_free(url):
    service = _client.ServiceClient(base_url=url, api_key=KEY)
    service.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4).close()


def test_sigterm_mid_job_closes_the_session_and_says_cancelled(engine_url, tmp_path):
    code, events = recipe(
        engine_url, tmp_path, "--save-every", "2", steps=50, emit=sigterm_at("step", 3)
    )
    assert code == 143
    assert kinds(events) == [
        "started", "session", "step", "step", "checkpoint", "step", "cancelled",
    ]  # fmt: skip
    assert events[-1].step == 3
    logged = (tmp_path / "out" / "progress.jsonl").read_text().splitlines()
    assert parse_line(logged[-1]).event == "cancelled"
    assert list((tmp_path / "sessions").iterdir()) == []  # its files on the host are gone
    assert_host_free(engine_url)


def test_a_second_sigterm_does_not_cut_the_cleanup_short(engine_url, tmp_path):
    # Process.terminate() signals uv and python, and uv forwards its own: python gets two.

    first = sigterm_at("step", 3)

    def hook(event):
        first(event)
        if event.event == "cancelled":
            os.kill(os.getpid(), signal.SIGTERM)  # would end pytest if not ignored

    code, events = recipe(engine_url, tmp_path, steps=50, emit=hook)
    assert code == 143 and events[-1].event == "cancelled"
    assert_host_free(engine_url)


def test_sigterm_before_any_session_still_says_cancelled(engine_url, tmp_path):
    code, events = recipe(engine_url, tmp_path, emit=sigterm_at("started"))
    assert code == 143
    assert kinds(events) == ["started", "cancelled"] and events[-1].step == 0
    assert_host_free(engine_url)


def test_sigterm_while_the_session_is_being_created_still_frees_the_host(tmp_path):
    """Cancel during a slow model load (a host's first job downloads the model): the engine
    finishes creating the session after the signal, and the recipe must still close it."""
    import time

    from postlab.engine.app import create_app

    from ..engine.conftest import tiny_factory

    inner = tiny_factory()

    def slow_factory(base_model):
        time.sleep(1.5)
        return inner(base_model)

    def cancel_soon(event):
        if event.event == "started":
            threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM)).start()

    app = create_app(KEY, slow_factory, sessions_dir=tmp_path / "sessions")
    with serve_engine(app=app) as url:
        code, events = recipe(url, tmp_path, emit=cancel_soon)
        assert code == 143 and kinds(events) == ["started", "session", "cancelled"]
        time.sleep(2)  # past the end of the model load
        assert_host_free(url)


def test_sigterm_handler_is_put_back_after_the_run(engine_url, tmp_path):

    before = signal.getsignal(signal.SIGTERM)
    recipe(engine_url, tmp_path, steps=1)
    assert signal.getsignal(signal.SIGTERM) is before


def test_engine_killed_after_step_3_resumes_and_finishes(tmp_path):
    server = EngineServer(tmp_path / "sessions")
    restarted = []

    def kill_after_step_3(event):
        if event.event == "step" and event.step == 3 and not restarted:
            restarted.append(True)
            server.restart()  # same port, same folder, nothing in memory

    try:
        code, events = recipe(
            server.url, tmp_path, "--save-every", "2", steps=5, emit=kill_after_step_3
        )
    finally:
        server.stop()
    assert code == 0, events[-1]
    assert kinds(events)[:9] == [
        "started", "session", "step", "step", "checkpoint", "step", "session", "resumed", "step",
    ]  # fmt: skip
    assert events[7].from_step == 2 and events[6].session_id != events[1].session_id
    assert [e.step for e in events if e.event == "step"] == [1, 2, 3, 3, 4, 5]
    steps = [e for e in events if e.event == "step"]
    assert steps[3].loss == pytest.approx(steps[2].loss, rel=1e-5)  # step 3 again, same result
    done = events[-1]
    assert done.event == "done"
    with serve_engine(tmp_path / "clean") as url:  # the same job without the restart
        _, clean = recipe(url, tmp_path / "c", "--save-every", "2", steps=5)
    clean_losses = [e.loss for e in clean if e.event == "step"]
    assert [x.loss for x in steps] == pytest.approx(clean_losses[:3] + clean_losses[2:], rel=1e-6)
    assert done.final_loss == pytest.approx(clean[-1].final_loss, rel=1e-6)
    sessions = sorted(p.name for p in (tmp_path / "sessions").iterdir())
    assert sessions == [done.session_id]  # the session from before the restart was deleted


class Battery:
    """A host that can be unplugged: like the app, it then stops the running session."""

    def __init__(self, tmp_path):
        self.on = False
        guards = Guards(only_on_power=True, on_battery=lambda: self.on)
        self.app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path / "s", guards=guards)
        self.server = EngineServer(app=self.app)

    def unplug(self, plug_in_after=None):
        self.on = True
        sid = self.app.state.engine.session.session_id
        r = httpx.delete(
            f"{self.server.url}/v1/sessions/{sid}",
            params={"reason": "on_battery"},
            headers={"Authorization": f"Bearer {KEY}"},
        )
        assert r.status_code == 200, r.text
        if plug_in_after is not None:
            threading.Timer(plug_in_after, self.plug_in).start()

    def plug_in(self):
        self.on = False


@pytest.fixture
def battery(tmp_path, monkeypatch):
    monkeypatch.setattr(sl_basic, "WAIT_POLL_S", 0.05)
    host = Battery(tmp_path)
    yield host
    host.server.stop()


def once(when, do):
    """An ``emit`` hook: ``do()`` the first time ``when(event)`` holds."""
    done = []

    def hook(event):
        if not done and when(event):
            done.append(True)
            do()

    return hook


@pytest.mark.parametrize(("unplugged_at", "from_step"), [(3, 2), (1, 0)])
def test_an_unplugged_host_pauses_the_job_until_it_is_plugged_in(
    battery, tmp_path, unplugged_at, from_step
):
    hook = once(
        lambda e: e.event == "step" and e.step == unplugged_at,
        lambda: battery.unplug(plug_in_after=0.4),
    )
    code, events = recipe(battery.server.url, tmp_path, "--save-every", "2", steps=5, emit=hook)
    assert code == 0, events[-1]
    at = kinds(events).index("waiting")
    assert events[at].reason == "on_battery" and kinds(events).count("waiting") == 1
    assert kinds(events)[at + 1 : at + 3] == ["session", "resumed"]
    assert events[at + 2].from_step == from_step
    assert [e.step for e in events[at:] if e.event == "step"] == list(range(from_step + 1, 6))
    sessions = [p.name for p in (tmp_path / "s").iterdir()]
    assert sessions == [events[-1].session_id]  # nothing left of the paused one


def disk_full(*_):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_full_disk_waits_with_the_result_until_there_is_room(engine_url, tmp_path, monkeypatch):
    """From the clean VM: the disk filled up during the job, and the finished model was lost."""
    monkeypatch.setattr(sl_basic, "WAIT_POLL_S", 0.05)
    unpack, tries = weights.unpack_adapter, []

    def full_twice(*args):
        tries.append(1)
        return disk_full() if len(tries) < 3 else unpack(*args)

    monkeypatch.setattr(weights, "unpack_adapter", full_twice)
    code, events = recipe(engine_url, tmp_path, steps=2)
    assert code == 0 and events[-1].event == "done"
    assert [e.reason for e in events if e.event == "waiting"] == ["disk_full"]  # said once
    at = kinds(events).index("waiting")
    assert kinds(events)[at - 1] == "download" and kinds(events)[at + 1] == "adapter"
    assert (tmp_path / "out" / "adapter" / "adapter_model.safetensors").exists()


def test_a_job_trains_on_while_its_own_log_cant_be_written(tmp_path, monkeypatch):
    log = sl_basic.LogFile(tmp_path / "progress.jsonl")
    write, full = log.file.write, [True]
    file = SimpleNamespace(write=lambda d: disk_full() if full[0] else write(d[:3]), close=int)
    log.file = file
    log.add("one")
    full[0] = False
    log.add("two")
    assert (tmp_path / "progress.jsonl").read_text() == "one\ntwo\n"  # nothing lost or cut
    monkeypatch.setattr(Path, "write_text", disk_full)
    sl_basic.State(job_id="j").save(tmp_path)  # only --resume needs it, and the next one may fit


def test_unplugged_after_the_adapter_arrived_still_ends_well(battery, tmp_path):
    hook = once(lambda e: e.event == "compare", lambda: battery.unplug(plug_in_after=0.4))
    code, events = recipe(battery.server.url, tmp_path, steps=2, emit=hook)
    assert code == 0, events[-1]
    assert kinds(events).count("adapter") == 1  # not downloaded twice
    prompts = [e.prompt for e in events if e.event == "compare"]
    assert len(prompts) == len(set(prompts)) == len(pirate.EVAL_PROMPTS)
    assert events[-1].event == "done"


def test_cancel_while_waiting_leaves_nothing_on_the_host(battery, tmp_path):
    def hook(event):
        if event.event == "step" and event.step == 3:
            battery.unplug()
        if event.event == "waiting":
            threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()

    code, events = recipe(battery.server.url, tmp_path, "--save-every", "2", steps=5, emit=hook)
    assert events[-1].event == "cancelled" and events[-1].step == 3
    assert list((tmp_path / "s").iterdir()) == []


def test_waiting_gives_up_on_a_host_that_is_ready_but_wont_resume(battery, tmp_path, monkeypatch):
    """PostLab 0.4.0 as the host: it never takes a job back that it stopped on battery."""

    def refuse(req, owner):
        raise APIError(503, "on_battery", "The host went on battery and stopped this job.")

    monkeypatch.setattr(battery.app.state.engine, "from_state", refuse)
    hook = once(
        lambda e: e.event == "step" and e.step == 3, lambda: battery.unplug(plug_in_after=0.1)
    )
    code, events = recipe(battery.server.url, tmp_path, "--save-every", "2", steps=5, emit=hook)
    assert code == 1 and events[-1].code == "on_battery"


def test_resume_flag_continues_from_state(engine_url, tmp_path):
    # the first run's session stays open on the host, as when the job process dies
    code, first = recipe(engine_url, tmp_path, "--save-every", "2", steps=3)
    assert code == 0
    old_session = first[-1].session_id
    code, events = recipe(engine_url, tmp_path, "--resume", steps=5)
    assert code == 0
    assert kinds(events)[:5] == ["started", "session", "resumed", "step", "step"]
    assert events[2].from_step == 3
    assert [e.step for e in events if e.event == "step"] == [4, 5]
    assert events[-1].first_loss == first[2].loss
    log = (tmp_path / "out" / "progress.jsonl").read_text().splitlines()
    assert len(log) == len(first) + len(events)  # appended, not replaced
    assert events[-1].session_id != old_session
    with serve_engine(tmp_path / "clean") as url:  # the same 5 steps without stopping
        _, clean = recipe(url, tmp_path / "c", "--save-every", "2", steps=5)
    clean_losses = [e.loss for e in clean if e.event == "step"]
    resumed = [e.loss for e in events if e.event == "step"]
    assert resumed == pytest.approx(clean_losses[3:], rel=1e-6)
    service = _client.ServiceClient(base_url=engine_url, api_key=KEY)
    with pytest.raises(_client.APIError):  # the old session's files were deleted
        weights.download(
            f"postlab://{old_session}/weights/step-2", str(tmp_path / "x"), service_client=service
        )


def test_resume_without_a_checkpoint_is_an_error(engine_url, tmp_path):
    code, events = recipe(engine_url, tmp_path, "--resume")
    assert code == 1
    assert events[-1].event == "error" and events[-1].code == "nothing_to_resume"


@pytest.mark.parametrize("content", ["nope", "[]x", '["ok", 3]', '{"a": 1}'])
def test_bad_eval_prompts_are_an_error_event(engine_url, tmp_path, content):
    prompts = tmp_path / "eval.json"
    prompts.write_text(content)
    code, events = recipe(engine_url, tmp_path, "--eval-prompts", str(prompts), steps=1)
    assert code == 1 and kinds(events) == ["error"]
    assert events[0].code == "invalid_eval_prompts"


class RecordingTokenizer(FakeTokenizer):
    def __init__(self):
        self.calls = []

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True):
        self.calls.append((messages, add_generation_prompt))
        return super().apply_chat_template(messages, add_generation_prompt, tokenize)


def test_custom_eval_prompts_are_asked_as_a_user_turn(engine_url, tmp_path):
    prompts = tmp_path / "eval.json"
    prompts.write_text(json.dumps(["One?", "Two?"]))
    tok = RecordingTokenizer()
    code, events = recipe(
        engine_url, tmp_path, "--eval-prompts", str(prompts), steps=1, tokenizer=tok
    )
    assert code == 0
    assert [e.prompt for e in events if e.event == "compare"] == ["One?", "Two?"]
    for prompt in ["One?", "Two?"]:  # rendered with the chat template, ready for the answer
        assert ([{"role": "user", "content": prompt}], True) in tok.calls


def test_prompt_completion_lines(tmp_path):
    data = tmp_path / "pc.jsonl"
    data.write_text(
        '{"prompt": "hi", "completion": "yo"}\n'
        '{"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}\n'
    )
    examples = load_examples(data)
    assert examples[0] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "yo"},
    ]
    d, _ = to_datum(FakeTokenizer(), examples[0], max_seq_len=100)
    assert sum(d.loss_fn_inputs["weights"].data) == 3  # "yo" + END, as for chat


@pytest.mark.parametrize(
    "line",
    ['{"prompt": "hi"}', '{"prompt": 1, "completion": "x"}', '{"prompt": "a", "completion": ""}'],
)
def test_bad_prompt_completion_lines(tmp_path, line):
    data = tmp_path / "pc.jsonl"
    data.write_text(line + "\n")
    with pytest.raises(DatasetError, match="line 1"):
        load_examples(data)


def test_bad_dataset_emits_error_event_and_exits_1(engine_url, tmp_path):
    key_file = tmp_path / "key"
    key_file.write_text(KEY)
    key_file.chmod(0o600)
    data = tmp_path / "bad.jsonl"
    data.write_text("nope\n")
    lines = []
    code = sl_basic.main(
        [
            "--host",
            engine_url,
            "--key-file",
            str(key_file),
            "--data",
            str(data),
            "--base-model",
            "unsloth/tiny-bnb-4bit",
            "--steps",
            "1",
        ],
        tokenizer=FakeTokenizer(),
        emit=lines.append,
    )
    assert code == 1
    (event,) = [parse_line(line) for line in lines]
    assert event.event == "error" and event.code == "invalid_dataset"
    assert "line 1" in event.message


@pytest.mark.slow  # needs the cached Qwen tokenizer
def test_recipe_exits_when_parent_dies(tmp_path):
    import contextlib
    import socket
    import subprocess
    import sys
    import time

    key = tmp_path / "key"
    key.write_text(KEY)
    key.chmod(0o600)
    hang = socket.socket()  # accepts connections (backlog) but never answers: the recipe blocks
    hang.bind(("127.0.0.1", 0))
    hang.listen(4)
    host = f"http://127.0.0.1:{hang.getsockname()[1]}"

    def spawn(extra: str) -> int:
        script = (
            f"{sys.executable} -I -m postlab.recipes.sl_basic --host {host} "
            f'--key-file "{key}" --data "{pirate.TRAIN_PATH}" {extra} > /dev/null 2>&1 & echo $!'
        )
        return int(subprocess.check_output(["/bin/sh", "-c", script], text=True).strip())

    def alive_after(pid: int, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            time.sleep(0.25)
        return True

    control = spawn("")  # no --parent-pid: must keep blocking on the silent host
    watched = spawn("--parent-pid $$")
    try:
        assert alive_after(control, 8), "control exited on its own; the test proves nothing"
        assert not alive_after(watched, 1), "recipe outlived its parent"
    finally:
        for pid in (control, watched):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 9)
        hang.close()
