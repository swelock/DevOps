"""GitFlow routing and promotion. Only the push job receives a write token."""

import json
import os
import re
import subprocess
import sys

TASK = re.compile(r"(feature|hotfix)/([1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*")
VERSION = r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"


def target(branch):
    task = TASK.fullmatch(branch)
    if task:
        return "develop" if task[1] == "feature" else "main"
    if re.fullmatch("release/" + VERSION, branch):
        return "main"
    if re.fullmatch("sync/" + VERSION, branch):
        return "develop"
    raise ValueError(f"Invalid GitFlow branch: {branch!r}")


def next_tag(tags, hotfix=False):
    versions = [tuple(map(int, m.groups())) for t in tags if (m := re.fullmatch(VERSION, t))]
    major, minor, patch = max(versions, default=(0, 0, 0))
    return f"v{major}.{minor}.{patch + 1}" if hotfix else f"v{major}.{minor + 1}.0"


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def api(path, **data):
    args = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
    if data:
        args += ["--method", "POST", "--input", "-"]
    result = subprocess.check_output(args, text=True, input=json.dumps(data) if data else None)
    return json.loads(result)


def ensure_branch(branch, sha):
    refs = api(f"git/matching-refs/heads/{branch}")
    ref = f"refs/heads/{branch}"
    for item in refs:
        if item["ref"] == ref:
            if item["object"]["sha"] != sha:
                raise ValueError(f"{branch} already points to another commit")
            return
    api("git/refs", ref=ref, sha=sha)


def pull(branch, sha):
    base = target(branch)
    owner = os.environ["GITHUB_REPOSITORY"].split("/")[0]
    task = TASK.fullmatch(branch)
    title, body = branch, f"Verified commit: {sha}"
    if task:
        issue = api(f"issues/{task[2]}")
        if issue["state"] != "open" or "pull_request" in issue:
            raise ValueError("An open Issue is required")
        title, body = issue["title"], f"Refs #{task[2]}\n\n{body}"
    prs = api(f"pulls?state=open&head={owner}:{branch}")
    pr = prs[0] if prs else api("pulls", head=branch, base=base, title=title, body=body)
    if pr["base"]["ref"] != base or pr["head"]["sha"] != sha or pr["draft"]:
        raise ValueError("Unexpected PR target, revision or draft status")
    print(pr["html_url"])
    if not pr.get("auto_merge"):
        # Enable only GitHub's protected auto-merge. Never approve or bypass review.
        command(
            "gh",
            "api",
            "graphql",
            "-f",
            "query=mutation($id:ID!){enablePullRequestAutoMerge(input:{"
            "pullRequestId:$id,mergeMethod:MERGE}){pullRequest{number}}}",
            "-f",
            f"id={pr['node_id']}",
        )


def release_tag(sha):
    merged = [
        p
        for p in api(f"commits/{sha}/pulls")
        if p["merged_at"]
        and p["merge_commit_sha"] == sha
        and p["base"]["ref"] == "main"
        and p["head"]["repo"]
        and p["head"]["repo"]["full_name"] == os.environ["GITHUB_REPOSITORY"]
    ]
    if len(merged) != 1 or target(merged[0]["head"]["ref"]) != "main":
        raise ValueError("Expected a merged release or hotfix PR")
    source = merged[0]["head"]["ref"]
    tags = command("git", "tag", "--merged", sha + "^1").splitlines()
    tag = next_tag(tags, source.startswith("hotfix/"))
    if source.startswith("release/") and source != f"release/{tag}":
        raise ValueError(f"Expected release/{tag}")
    for item in api(f"git/matching-refs/tags/{tag}"):
        if item["ref"] == "refs/tags/" + tag:
            obj = item["object"]
            if obj["type"] != "tag" or api("git/tags/" + obj["sha"])["object"]["sha"] != sha:
                raise ValueError("Published tag conflict")
            return tag
    obj = api("git/tags", tag=tag, message=f"Verified release {tag}", object=sha, type="commit")
    api("git/refs", ref=f"refs/tags/{tag}", sha=obj["sha"])
    return tag


def promote(branch, sha):
    if api(f"git/ref/heads/{branch}")["object"]["sha"] != sha:
        raise ValueError("Branch has advanced since verification")
    if branch == "develop":
        if command("git", "rev-parse", "origin/main^{tree}") == command(
            "git", "rev-parse", "HEAD^{tree}"
        ):
            print("Already synchronized with main")
            return
        tags = command("git", "tag", "--merged", "origin/main").splitlines()
        branch = "release/" + next_tag(tags)
        ensure_branch(branch, sha)
    elif branch == "main":
        branch = "sync/" + release_tag(sha)
        ensure_branch(branch, sha)
    pull(branch, sha)


if __name__ == "__main__":
    if sys.argv[1] == "route":
        if target(sys.argv[2]) != sys.argv[3]:
            raise SystemExit("Incorrect GitFlow destination")
    elif sys.argv[1] == "promote":
        promote(os.environ["GITHUB_REF_NAME"], os.environ["GITHUB_SHA"])
    else:
        raise SystemExit("Expected route or promote")
