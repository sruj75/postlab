"""``scripts/publish.sh`` reaches every Mac, so it's tried here with stand-ins for GitHub: what
isn't right stops it before anything is sent."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
PAGE = "<!doctype html>new"
NOTES = "# What's new\n\n## 0.7.0\n\n2027-01-02\n\n- **Links.**\n\n## 0.5.0\n\n- Old\n"

# Each says what it was asked for in `asked`, and answers from a file.
GH = """#!/usr/bin/env bash
echo "gh $*" >>"$FAKE/asked"
case "$*" in
  "repo view"*) echo PUBLIC ;;
  *check-runs*) cat "$FAKE/checks" ;;
  *"/pages "*) echo workflow ;;
  *contents/page*) cat "$FAKE/on-main" ;;
  "workflow run"*) [[ -e "$FAKE/stuck" ]] || cp "$FAKE/on-main" "$FAKE/online" ;;
  "release create"*) printf '%s' "${@: -1}" >"$FAKE/notes" ;;
esac
"""
CURL = '#!/usr/bin/env bash\ncat "$FAKE/online"\n'


@pytest.fixture
def publish(tmp_path):
    repo, fake = tmp_path / "repo", tmp_path / "fake"
    files = {
        "page/index.html": PAGE,
        "CHANGELOG.md": NOTES,
        ".gitignore": "dist/\n",
        "desktop/crates/core/src/app.rs": 'const LINK_PAGE: &str = "https://example.com/connect/";\n',
        "dist/latest.json": '{"version": "0.7.0"}',
        **{f"dist/PostLab-0.7.0.{end}": end for end in ("dmg", "sha256", "app.tar.gz")},
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    (repo / "scripts").mkdir()
    shutil.copy(REPO / "scripts/publish.sh", repo / "scripts")
    fake.mkdir()
    for name, text in {"gh": GH, "curl": CURL, "sleep": "#!/bin/sh\n"}.items():
        (fake / name).write_text(text)
        (fake / name).chmod(0o755)
    for name, text in {"checks": "success", "on-main": PAGE, "online": PAGE, "asked": ""}.items():
        (fake / name).write_text(text)

    def run(answer="0.7.0\n", version="0.7.0"):
        git = ["git", "-C", repo, "-c", "user.name=x", "-c", "user.email=x@example.com"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "x", "--allow-empty"], check=True)
        env = {"PATH": f"{fake}:/usr/bin:/bin", "FAKE": str(fake), "HOME": str(tmp_path)}
        command = ["bash", repo / "scripts/publish.sh", version]
        done = subprocess.run(command, input=answer, env=env, capture_output=True, text=True)
        return done, (fake / "asked").read_text()

    run.repo, run.fake = repo, fake
    return run


def test_it_publishes_with_the_notes_of_that_version(publish):
    done, asked = publish()
    assert done.returncode == 0, done.stderr
    assert "release create v0.7.0" in asked and "workflow run" not in asked
    assert (publish.fake / "notes").read_text().strip() == "2027-01-02\n\n- **Links.**"
    assert "- **Links.**" in done.stdout  # seen before the yes


def test_a_new_page_is_online_first(publish):
    (publish.fake / "online").write_text("old")
    done, asked = publish()
    assert done.returncode == 0, done.stderr
    assert asked.index("workflow run page.yml") < asked.index("release create")


@pytest.mark.parametrize(
    ("file", "text", "why"),
    [
        ("fake/checks", "failure", "aren't green: failure"),
        ("fake/checks", "failure, success", "aren't green"),
        ("fake/checks", "still running", "aren't green"),
        ("fake/checks", "", "there are none"),
        ("repo/CHANGELOG.md", "## 0.5.0\n\n- Old\n", "says nothing about 0.7.0"),
        ("repo/CHANGELOG.md", "## 0.7.0\n\n## 0.5.0\n\n- Old\n", "says nothing about 0.7.0"),
        ("repo/CHANGELOG.md", "## 0.7.0\n\nNot released yet.\n", "isn't released yet"),
        ("repo/dist/latest.json", '{"version": "0.6.0"}', "for another version"),
        ("repo/page/index.html", "not on main", "page/index.html on main is another one"),
    ],
)
def test_what_isnt_right_stops_it_before_it_asks(publish, file, text, why):
    (publish.repo.parent / file).write_text(text)
    done, asked = publish()
    assert done.returncode == 1 and why in done.stderr
    assert "Type the version" not in done.stdout
    assert "release create" not in asked and "workflow run" not in asked


def test_another_answer_than_the_version_is_a_no(publish):
    (publish.fake / "online").write_text("old")
    for answer in ("yes\n", "0.7\n", "\n"):
        done, asked = publish(answer)
        assert done.returncode == 1 and "not published" in done.stderr
        assert "release create" not in asked and "workflow run" not in asked


def test_a_page_that_doesnt_come_stops_it(publish):
    (publish.fake / "online").write_text("old")
    (publish.fake / "stuck").touch()
    done, asked = publish()
    assert done.returncode == 1 and "nothing is published" in done.stderr
    assert "release create" not in asked
