"""An adapter from another Mac is unpacked safely on this one."""

import io
import tarfile

import pytest

from postlab import _weights as weights

from ..conftest import begin, save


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


def test_what_the_engine_sends_is_exactly_the_adapter(engine, tmp_path):
    path, out = save(engine, begin(engine)), tmp_path / "adapter"
    weights.unpack_adapter(engine.get_bytes("/v1/weights/archive", {"path": path}), out)
    assert sorted(p.name for p in out.iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
    ]
    assert (out / "adapter_model.safetensors").stat().st_size > 0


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
