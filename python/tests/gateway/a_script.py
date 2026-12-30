"""What most scripts do, for any version of the library: test_versions.py runs it. It knows nothing
of PostLab: the address and the key are in the environment."""

import json
import sys

import tinker

MODEL, ROWS = sys.argv[1], json.loads(sys.argv[2])


def example(tokens, asked):
    """The first ``asked`` tokens are the question. It learns the others."""
    weights = [0.0] * (asked - 1) + [1.0] * (len(tokens) - asked)
    return tinker.Datum(
        model_input=tinker.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={"target_tokens": tokens[1:], "weights": weights},
    )


def doubled(data, logprobs):
    loss = -2 * sum(
        (lp * d.loss_fn_inputs["weights"].to_torch()).sum()
        for d, lp in zip(data, logprobs, strict=True)
    )
    return loss, {"doubled": loss.item()}


def sampler_of(client):
    made = client.save_weights_and_get_sampling_client("now")
    return made.result() if hasattr(made, "result") else made


data = [example(*row) for row in ROWS]
adam = tinker.AdamParams(learning_rate=1e-2)
service = tinker.ServiceClient()
models = [m.model_name for m in service.get_server_capabilities().supported_models]
client = service.create_lora_training_client(MODEL, rank=4, seed=1)
losses = []
for _ in range(3):
    step = client.forward_backward(data, "cross_entropy")
    client.optim_step(adam).result()
    losses.append(step.result().metrics["loss:sum"])
own = client.forward_backward_custom(data, doubled).result().metrics["doubled"]
client.optim_step(adam).result()
path = client.save_state("four").result().path

prompt = tinker.ModelInput.from_ints([3, 7, 11])
sampler = sampler_of(client)
params = tinker.SamplingParams(max_tokens=8, temperature=0.0, stop=[])
answers = sampler.sample(prompt, 2, params).result().sequences
scores = sampler.compute_logprobs(prompt).result()

again = service.create_training_client_from_state_with_optimizer(path)
after = [c.forward(data, "cross_entropy").result().metrics["loss:sum"] for c in (client, again)]
saved = service.create_rest_client().list_checkpoints(client.model_id).result().checkpoints
said = {
    "models": len(models) > 0,
    "losses": losses,
    "own": own,
    "answers": [list(one.tokens) for one in answers],
    "scores": list(scores)[1:],
    "after": after,
    "saved": sorted(one.checkpoint_id for one in saved),
}
print("SAID", tinker.__version__, json.dumps(said))
