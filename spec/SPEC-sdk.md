# Spec: sdk — V1

Status: **approved** 2026-12-20. Module id: `sdk`. Depends on the `engine` HTTP API (`SPEC-engine.md`).
**Since 0.6 `import postlab` gives own code the official client under our name** ([SPEC-gateway](SPEC-gateway.md)); this
older one is inside, for the self-test, Try it and Finish. Inherits Tech Stack, Commands, Project Structure, Code Style and Boundaries from
`SPEC-engine.md`. Only differences are listed here.

## Objective

`import postlab` gives the renter a Python client with the **same names and call shapes
as Tinker's SDK**. A training loop written for Tinker's core primitives runs against a
PostLab host by changing only the import and the client constructor:

```python
import postlab as tinker
from postlab import types

service = tinker.ServiceClient(base_url="http://127.0.0.1:…", api_key="…")  # or POSTLAB_BASE_URL / POSTLAB_API_KEY
tc = service.create_lora_training_client(base_model="unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit", rank=32)
tok = tc.get_tokenizer()

fwd = tc.forward_backward(batch, "cross_entropy")        # returns APIFuture right away
opt = tc.optim_step(types.AdamParams(learning_rate=1e-4))
print(fwd.result().metrics["loss:sum"]); opt.result()

ckpt = tc.save_state("step-50").result().path            # postlab://<sid>/weights/step-50
sampler = tc.save_weights_and_get_sampling_client()
out = sampler.sample(prompt=types.ModelInput.from_ints(ids), num_samples=1,
                     sampling_params=types.SamplingParams(max_tokens=64, temperature=0)).result()
postlab.weights.download(tinker_path=sampler.model_path, output_dir="./adapter",
                         service_client=service)  # without it: POSTLAB_BASE_URL / POSTLAB_API_KEY
```

## Public surface (V1)

| Object | Methods and fields (Tinker names) |
|---|---|
| `ServiceClient(base_url=None, api_key=None)` | `create_lora_training_client(base_model, rank=32, seed=None, train_mlp=True, train_attn=True, train_unembed=True)`, `create_training_client_from_state(path)`, `create_training_client_from_state_with_optimizer(path)`, `create_sampling_client(model_path=None, base_model=None)`, `get_server_capabilities()` |
| `TrainingClient` | `forward_backward(data, loss_fn, loss_fn_config=None)`, `forward(...)`, `optim_step(optim_params=None, *, adam_params=None)`, `save_state(name)`, `save_weights_for_sampler(name)`, `save_weights_and_get_sampling_client(name=None)`, `create_sampling_client(model_path)`, `get_tokenizer()`, `get_info()`, `close()` (PostLab-only: ends the host session) |
| `SamplingClient` | `sample(prompt, num_samples, sampling_params)`, `get_tokenizer()`, `model_path` (PostLab-only attribute: Tinker 0.43 has none) |
| `APIFuture[T]` | `.result(timeout=None)`, `.result_async()`, and `await`-able; `.done()` is a PostLab extra (Tinker's future has none) |
| `postlab.types` | `ModelInput` (`from_ints`, `to_ints`, `length`, `append_int`), `EncodedTextChunk`, `TensorData` (`from_numpy`, `to_numpy`, `tolist`), `Datum`, `AdamParams`, `SamplingParams`, `ForwardBackwardOutput`, `SampleResponse`, `SampledSequence`, `SaveWeightsResponse`, `OptimStepResponse` |
| `postlab.weights.download(tinker_path, output_dir, *, service_client=None)` | Downloads and extracts the adapter archive. Mirrors the cookbook helper name (it's in `tinker_cookbook`, not `tinker`, so the parity test skips it). |

`Datum` accepts a plain list or numpy array for `loss_fn_inputs` values and converts it to
`TensorData`, the same as Tinker's `Datum.__post_init__`. The tokenizer is the Hugging
Face tokenizer for `base_model`, loaded on the renter's Mac (`transformers`, imported
only when first needed).

## Behavior

- **Ordering:** each `TrainingClient` sends requests on one background thread, in the
  order they were called. Calls return an `APIFuture` right away, so the loop never
  blocks until `.result()`.
- **Retries:** connection errors, timeouts and `5xx` responses other than `507`,
  `503 on_battery`, `503 low_battery` and `500 gpu_failed` (the host says so on purpose; added at G3, where
  retrying it held the renter's error back for the whole minute) are
  retried with exponential backoff (0.5s → 8s) for up to **60 seconds in total**, counted from the first failure (0.5; it
  was from the call's start, but a slow step on a connection that goes quiet used most of that up). Each
  call gets an `Idempotency-Key` (a UUID) once, and every retry reuses it, so the engine
  never applies a step twice. `4xx` errors are raised at once as `postlab.APIError(code,
  message)`. When the time runs out, the SDK raises the last `5xx` error, or
  `APIError(503, "unavailable")` if the host never answered.
- **Config:** settings come from the constructor arguments first, then `POSTLAB_BASE_URL`
  and `POSTLAB_API_KEY`. The SDK never writes the key to disk or logs.
- **Dependencies:** `httpx`, `pydantic`, `numpy`, and `transformers` for the tokenizer
  only. The SDK **does not import PyTorch**, so it installs on any Mac.

## Testing strategy

- **Unit:** `Datum` coercion matches Tinker's dtypes (`target_tokens` → int64, `weights`
  → float32); `ModelInput.from_ints` and `to_ints` round-trip; pydantic JSON matches the
  engine's wire examples exactly (golden JSON files shared with the engine tests).
- **Against the engine** (in process, tiny model): futures resolve in submission order;
  a fake proxy that drops the first two connections still gives exactly one gradient
  application; a host that's down for over 60 seconds raises `APIError("unavailable")`;
  `weights.download` produces loadable adapter files.
- **Parity check:** a test runs the same 10-line loop with `import postlab as tinker` and
  asserts that every attribute it uses exists on the real `tinker` package v0.43.0, which
  is installed in the dev extra only for this check. This catches drift in names.

## Success criteria

1. The example at the top runs unchanged, apart from the URL and key, against a local
   engine.
2. The name-parity test passes for every name listed in the Public surface table.
3. A forced network drop of under 60 seconds during training gives the same final loss
   as a run with no drop, with the same seed and data.

## Boundaries (differences from the engine spec)

- **Ask first:** adding any Tinker API outside the table above.
- **Never:** import `torch` in the SDK; silently swallow a failed future, because every
  failure must surface on `.result()`.

## Out of scope (deferred)

- `forward_backward_custom`, the RL loss inputs (`advantages` and the others) and
  multimodal `ImageChunk`.
- `RestClient`, checkpoint listing and the `tinker` CLI.
- Async-native clients (`*_async` methods). `APIFuture` is still `await`-able.

## Resolved questions

1. Installing the real `tinker` package in the dev extra, only for the name-parity test, is approved. It never ships in the app.
