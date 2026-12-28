"""weights.download: fetch a checkpoint's adapter and unpack it safely on the renter's Mac."""

import io
import tarfile

import pytest

from postlab import _client
from postlab import _types as types
from postlab import _weights as weights

from ..conftest import KEY
from ..engine.conftest import datum

BASE = "unsloth/tiny-bnb-4bit"


def make_tar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            elif kind == "symlink":
                info.type, info.linkname = tarfile.SYMTYPE, data
                tar.addfile(info)
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
    return buf.getvalue()


GOOD = [("adapter_model.safetensors", b"w", "file"), ("adapter_config.json", b"{}", "file")]


def test_download_unpacks_exactly_the_adapter(service, tmp_path):
    tc = service.create_lora_training_client(base_model=BASE, rank=4, seed=1)
    tc.forward_backward([datum([1, 5, 9, 13], 1)], "cross_entropy")
    tc.optim_step(types.AdamParams(learning_rate=1e-2))
    path = tc.save_weights_for_sampler("final").result().path
    out = tmp_path / "adapter"
    got = weights.download(tinker_path=path, output_dir=str(out), service_client=service)
    assert got == str(out)
    assert sorted(p.name for p in out.iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
    ]
    assert (out / "adapter_model.safetensors").stat().st_size > 0


def test_download_reads_config_from_environment(service, engine_url, tmp_path, monkeypatch):
    tc = service.create_lora_training_client(base_model=BASE, rank=4)
    path = tc.save_weights_for_sampler("x").result().path
    monkeypatch.setenv("POSTLAB_BASE_URL", engine_url)
    monkeypatch.setenv("POSTLAB_API_KEY", KEY)
    weights.download(tinker_path=path, output_dir=str(tmp_path / "a"))
    assert (tmp_path / "a" / "adapter_config.json").exists()


def test_download_of_a_missing_checkpoint_is_an_api_error(service, tmp_path):
    with pytest.raises(_client.APIError) as e:
        weights.download(
            tinker_path="postlab://s_abc123/sampler_weights/nope",
            output_dir=str(tmp_path / "a"),
            service_client=service,
        )
    assert e.value.code == "checkpoint_not_found"
    assert not (tmp_path / "a").exists()


def test_good_archive_is_unpacked(tmp_path):
    weights.unpack_adapter(make_tar(GOOD), tmp_path / "out")
    assert (tmp_path / "out" / "adapter_model.safetensors").read_bytes() == b"w"


@pytest.mark.parametrize(
    "members",
    [
        [("../evil.txt", b"x", "file"), *GOOD],
        [("/tmp/evil.txt", b"x", "file"), *GOOD],
        [("sub/adapter_model.safetensors", b"x", "file"), GOOD[1]],
        [("adapter_model.safetensors", "/etc/passwd", "symlink"), GOOD[1]],
        [("adapter_model.safetensors", b"", "dir"), GOOD[1]],
        [*GOOD, ("extra.py", b"print(1)", "file")],
        [GOOD[0]],
        [*GOOD, GOOD[0]],
    ],
)
def test_hostile_archives_are_refused_and_nothing_is_written(tmp_path, members):
    with pytest.raises(ValueError):
        weights.unpack_adapter(make_tar(members), tmp_path / "out")
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "evil.txt").exists()


def test_not_a_tarball_is_refused(tmp_path):
    with pytest.raises(ValueError):
        weights.unpack_adapter(b"not a tar", tmp_path / "out")


def test_server_capabilities(service):
    info = service.get_server_capabilities()
    assert isinstance(info, types.InfoResponse)
    assert info.chip.startswith("Apple") and info.busy is False
