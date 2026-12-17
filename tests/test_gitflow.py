"""GitFlow must halt on mismatches, including during retries."""

from unittest.mock import Mock, call

import pytest

from ci import gitflow as flow

SHA = "1" * 40
REPO = "campus/project"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    mock = Mock()
    monkeypatch.setattr(flow, "api", mock)
    return mock


@pytest.mark.parametrize(
    "head,base",
    [
        ("feature/18-room-area", "develop"),
        ("release/v0.5.0", "main"),
        ("hotfix/20-restore", "main"),
        ("sync/v0.5.0", "develop"),
    ],
)
def test_route(head, base):
    assert flow.target(head) == base


@pytest.mark.parametrize("head", ["main", "feature/no-task", "release/latest", "release/v1.02.0"])
def test_invalid_route(head):
    with pytest.raises(ValueError):
        flow.target(head)


def test_versions():
    tags = ["v0.9.9", "test", "v0.11.3", "v0.2.0"]
    assert flow.next_tag(tags) == "v0.12.0"
    assert flow.next_tag(tags, hotfix=True) == "v0.11.4"


def test_reject_stale_push(api):
    api.return_value = {"object": {"sha": "2" * 40}}
    with pytest.raises(ValueError, match="advanced"):
        flow.promote("develop", SHA)
    assert api.call_count == 1


def test_reject_closed_issue(api):
    api.return_value = {"state": "closed"}
    with pytest.raises(ValueError, match="Issue"):
        flow.pull("feature/18-area", SHA)


def test_reuse_pr(api, monkeypatch):
    command = Mock()
    monkeypatch.setattr(flow, "command", command)
    pr = {
        "head": {"sha": SHA},
        "base": {"ref": "develop"},
        "draft": False,
        "html_url": "pr",
        "node_id": "id",
        "auto_merge": {"merge_method": "merge"},
    }
    api.side_effect = [{"state": "open", "title": "area"}, [pr]]
    flow.pull("feature/18-area", SHA)
    assert api.call_count == 2
    command.assert_not_called()


def test_develop_to_release(api, monkeypatch):
    command = Mock(side_effect=["old-tree", "new-tree", "v0.4.0", "ok"])
    monkeypatch.setattr(flow, "command", command)
    api.side_effect = [
        {"object": {"sha": SHA}},
        [],
        {},
        [],
        {
            "base": {"ref": "main"},
            "head": {"sha": SHA},
            "draft": False,
            "html_url": "pr",
            "node_id": "id",
        },
    ]
    flow.promote("develop", SHA)
    assert call("git/refs", ref="refs/heads/release/v0.5.0", sha=SHA) in api.call_args_list
    assert api.call_args.kwargs["base"] == "main"
    assert "enablePullRequestAutoMerge" in str(command.call_args)


def test_sync_does_not_loop(api, monkeypatch):
    monkeypatch.setattr(flow, "command", Mock(return_value="same-tree"))
    api.return_value = {"object": {"sha": SHA}}
    flow.promote("develop", SHA)
    assert api.call_count == 1


def test_branch_conflict(api):
    api.return_value = [{"ref": "refs/heads/release/v1.0.0", "object": {"sha": "other"}}]
    with pytest.raises(ValueError, match="another commit"):
        flow.ensure_branch("release/v1.0.0", SHA)
    assert api.call_count == 1


def test_main_requires_merged_pr(api):
    api.return_value = []
    with pytest.raises(ValueError, match="merged release"):
        flow.release_tag(SHA)


def merged(source):
    return [
        {
            "merged_at": "date",
            "merge_commit_sha": SHA,
            "base": {"ref": "main"},
            "head": {"repo": {"full_name": REPO}, "ref": source},
        }
    ]


def test_tag_once_and_sync(api, monkeypatch):
    monkeypatch.setattr(flow, "command", Mock(return_value="v0.4.0"))
    pull = Mock()
    monkeypatch.setattr(flow, "pull", pull)
    api.side_effect = [
        {"object": {"sha": SHA}},
        merged("release/v0.5.0"),
        [],
        {"sha": "tag-id"},
        {},
        [],
        {},
    ]
    flow.promote("main", SHA)
    assert call("git/refs", ref="refs/tags/v0.5.0", sha="tag-id") in api.call_args_list
    pull.assert_called_once_with("sync/v0.5.0", SHA)


def test_existing_hotfix_tag_cannot_move(api, monkeypatch):
    monkeypatch.setattr(flow, "command", Mock(return_value="v0.4.0"))
    api.side_effect = [
        merged("hotfix/20-restore"),
        [{"ref": "refs/tags/v0.4.1", "object": {"type": "tag", "sha": "tag-id"}}],
        {"object": {"sha": "old"}},
    ]
    with pytest.raises(ValueError, match="conflict"):
        flow.release_tag(SHA)
    assert api.call_count == 3
