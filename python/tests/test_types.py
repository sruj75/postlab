"""Wire types: golden fixtures round-trip exactly, and Tinker's coercion rules hold."""

import json
from pathlib import Path

import numpy as np
import pydantic
import pytest

from postlab import _types as types

FIXTURES = Path(__file__).resolve().parents[2] / "spec" / "fixtures"

GOLDEN = {
    "model_input.json": types.ModelInput,
    "datum.json": types.Datum,
    "adam_params.json": types.AdamParams,
    "sampling_params.json": types.SamplingParams,
    "create_session_request.json": types.CreateSessionRequest,
    "create_session_response.json": types.CreateSessionResponse,
    "from_state_request.json": types.FromStateRequest,
    "forward_backward_request.json": types.ForwardBackwardRequest,
    "forward_backward_output.json": types.ForwardBackwardOutput,
    "optim_step_request.json": types.OptimStepRequest,
    "optim_step_response.json": types.OptimStepResponse,
    "save_request.json": types.SaveRequest,
    "save_weights_response.json": types.SaveWeightsResponse,
    "delete_session_response.json": types.DeleteSessionResponse,
    "sample_request.json": types.SampleRequest,
    "sample_response.json": types.SampleResponse,
    "health_response.json": types.HealthResponse,
    "info_response.json": types.InfoResponse,
    "error_response.json": types.ErrorResponse,
}


def test_every_fixture_has_a_model():
    on_disk = {p.name for p in (FIXTURES / "wire").glob("*.json")}
    assert on_disk == set(GOLDEN)


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden_fixture_round_trips(name):
    raw = json.loads((FIXTURES / "wire" / name).read_text())
    model = GOLDEN[name].model_validate(raw)
    assert model.model_dump(mode="json") == raw


def test_new_fields_are_only_sent_when_used():
    """A 0.5 host refuses fields it doesn't know."""
    old = types.CreateSessionRequest(base_model="m")
    assert "lora_alpha" not in old.model_dump(mode="json")
    assert "lora_alpha" not in old.model_dump_json()
    new = types.CreateSessionRequest(base_model="m", lora_alpha=32)
    assert types.CreateSessionRequest.model_validate_json(new.model_dump_json()) == new
    ask = {"base_model": "m", "prompt": types.ModelInput.from_ints([1])}
    assert "prompt_logprobs" not in types.SampleRequest(**ask).model_dump()
    assert types.SampleRequest(**ask, prompt_logprobs=True).model_dump()["prompt_logprobs"] is True
    assert types.SampleResponse(sequences=[]).model_dump() == {"sequences": []}


def test_model_input_helpers():
    mi = types.ModelInput.from_ints([5, 6, 7])
    assert mi.to_ints() == [5, 6, 7]
    assert mi.length == 3
    assert mi.append_int(8).to_ints() == [5, 6, 7, 8]
    assert types.ModelInput.empty().length == 0


def test_datum_coerces_lists_by_key_like_tinker():
    d = types.Datum(
        model_input=types.ModelInput.from_ints([1, 2, 3]),
        loss_fn_inputs={"target_tokens": [2, 3, 4], "weights": [0, 1, 1]},
    )
    tt, w = d.loss_fn_inputs["target_tokens"], d.loss_fn_inputs["weights"]
    assert (tt.dtype, tt.data, tt.shape) == ("int64", [2, 3, 4], [3])
    assert (w.dtype, w.data, w.shape) == ("float32", [0.0, 1.0, 1.0], [3])


def test_datum_coerces_numpy_arrays():
    d = types.Datum(
        model_input=types.ModelInput.from_ints([1, 2]),
        loss_fn_inputs={"target_tokens": np.array([2, 3], dtype=np.int32), "weights": np.ones(2)},
    )
    assert d.loss_fn_inputs["target_tokens"].dtype == "int64"
    assert d.loss_fn_inputs["weights"].to_numpy().dtype == np.float32


def test_tensor_data_numpy_round_trip():
    arr = np.arange(6, dtype=np.float32).reshape(2, 3)
    td = types.TensorData.from_numpy(arr)
    assert td.shape == [2, 3]
    np.testing.assert_array_equal(td.to_numpy(), arr)
    assert td.tolist() == arr.tolist()


def test_tensor_data_rejects_shape_mismatch():
    with pytest.raises(pydantic.ValidationError):
        types.TensorData(data=[1, 2, 3], dtype="int64", shape=[2])


def test_datum_rejects_unknown_loss_input_key():
    with pytest.raises(pydantic.ValidationError):
        types.Datum(model_input=types.ModelInput.from_ints([1]), loss_fn_inputs={"bogus": [1]})


def test_v1_accepts_only_cross_entropy():
    raw = json.loads((FIXTURES / "wire" / "forward_backward_request.json").read_text())
    raw["loss_fn"] = "ppo"
    with pytest.raises(pydantic.ValidationError):
        types.ForwardBackwardRequest.model_validate(raw)


def test_sample_request_needs_exactly_one_model():
    raw = json.loads((FIXTURES / "wire" / "sample_request.json").read_text())
    raw["base_model"] = "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit"
    with pytest.raises(pydantic.ValidationError):
        types.SampleRequest.model_validate(raw)
    raw["model_path"] = raw["base_model"] = None
    with pytest.raises(pydantic.ValidationError):
        types.SampleRequest.model_validate(raw)


def test_unknown_fields_are_rejected():
    with pytest.raises(pydantic.ValidationError):
        types.AdamParams.model_validate({"learning_rate": 1e-4, "momentum": 0.9})


def test_adam_defaults_match_tinker():
    p = types.AdamParams()
    assert (p.learning_rate, p.beta1, p.beta2, p.eps) == (1e-4, 0.9, 0.95, 1e-12)
    assert (p.weight_decay, p.grad_clip_norm) == (0.0, 0.0)
