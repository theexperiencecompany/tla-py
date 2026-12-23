#!/usr/bin/env python3
"""Regenerate the live GitHub status block on every bug page, and docs/bugs/status.json.

Reads `issue: owner/repo#n` from each docs/bugs/<slug>.md frontmatter, asks GitHub for the
issue and the pull requests that fix it, and rewrites the block between the status markers.
status.json holds the same status for scripts/bug_index.py, which builds the bugs table.
Needs GITHUB_TOKEN. Any failed fetch exits non-zero and names the page.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BUGS = Path(__file__).resolve().parent.parent / "docs" / "bugs"
STATUS_FILE = BUGS / "status.json"
START, END = "<!-- status:start -->", "<!-- status:end -->"
DIFF_LINES = 80
API = "https://api.github.com"
ISSUE_RE = re.compile(r"^issue:\s*(\S+?)#(\d+)\s*$", re.M)
CLOSING_RE = r"(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\s*:?\s+(?:[\w.-]+/[\w.-]+)?#{n}\b"

QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      number url state stateReason
      closedByPullRequestsReferences(first: 20, includeClosedPrs: true) { nodes { ...pr } }
      timelineItems(first: 100, itemTypes: [CROSS_REFERENCED_EVENT]) {
        nodes { ... on CrossReferencedEvent { source { ... on PullRequest { ...pr body title } } } }
      }
    }
  }
}
fragment pr on PullRequest {
  number url state merged additions deletions author { login }
  baseRepository { nameWithOwner }
}
"""


def request(url: str, body: dict | None = None, accept: str = "application/vnd.github+json") -> str:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": accept,
                 "User-Agent": "tla-py-bug-status"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode()


def graphql(variables: dict) -> dict:
    out = json.loads(request(f"{API}/graphql", {"query": QUERY, "variables": variables}))
    if out.get("errors"):
        raise RuntimeError(f"GraphQL errors: {out['errors']}")
    issue = out["data"]["repository"]["issue"]
    if issue is None:
        raise RuntimeError("issue not found")
    return issue


def linked_prs(issue: dict) -> list[dict]:
    """PRs GitHub links as closing, plus cross-referencing PRs that say fixes/closes #n."""
    prs = {pr["number"]: pr for pr in issue["closedByPullRequestsReferences"]["nodes"]}
    closing = re.compile(CLOSING_RE.format(n=issue["number"]), re.I)
    for node in issue["timelineItems"]["nodes"]:
        src = node.get("source")
        if src and src.get("number") and closing.search(f"{src['title']}\n{src['body']}"):
            prs.setdefault(src["number"], src)
    merged = [pr for pr in prs.values() if pr["merged"]]
    return merged[:1] or [pr for pr in prs.values() if pr["state"] == "OPEN"]


def fetch_diff(pr: dict) -> str:
    repo = pr["baseRepository"]["nameWithOwner"]
    return request(f"{API}/repos/{repo}/pulls/{pr['number']}", accept="application/vnd.github.diff")


def icon(name: str, cls: str) -> str:
    return f'<span class="gh-{cls}">:octicons-{name}-16:</span>'


def issue_icon(issue: dict) -> str:
    if issue["state"] == "OPEN":
        return icon("issue-opened", "open")
    if issue["stateReason"] == "NOT_PLANNED":
        return icon("skip", "muted")
    return icon("issue-closed", "merged")


def issue_label(issue: dict) -> str:
    if issue["state"] == "OPEN":
        return "open"
    return "closed as not planned" if issue["stateReason"] == "NOT_PLANNED" else "closed"


def pr_icon(pr: dict) -> str:
    if pr["merged"]:
        return icon("git-merge", "merged")
    return icon("git-pull-request", "open") if pr["state"] == "OPEN" else icon("git-pull-request-closed", "closed")


def pr_state(pr: dict) -> str:
    return "merged" if pr["merged"] else pr["state"].lower()


def render_diff(pr: dict) -> str:
    lines = fetch_diff(pr).splitlines()
    shown = lines[:DIFF_LINES]
    if len(lines) > DIFF_LINES:
        shown.append(f"... {len(lines) - DIFF_LINES} more lines, see the full diff on GitHub")
    body = "\n".join(f"    {line}" if line else "" for line in shown)
    return (f'??? note pr-diff "Diff of #{pr["number"]}"\n\n    ```diff\n{body}\n    ```\n\n'
            f'    [Full diff on GitHub]({pr["url"]}.diff)\n')


def muted(text: str) -> str:
    return f'<span class="gh-muted">{text}</span>'


def render_block(repo: str, issue: dict, prs: list[dict]) -> str:
    lines = [f'{issue_icon(issue)} Issue [{repo}#{issue["number"]}]({issue["url"]}) {muted("· " + issue_label(issue))}']
    for pr in prs:
        login = pr["author"]["login"]
        lines.append(
            f'{pr_icon(pr)} Pull request [{pr["baseRepository"]["nameWithOwner"]}#{pr["number"]}]({pr["url"]}) '
            f'{muted(f"· {pr_state(pr)} · by")} [@{login}](https://github.com/{login}) {muted("·")} '
            f'<span class="fix-add">+{pr["additions"]}</span> <span class="fix-del">\u2212{pr["deletions"]}</span>'
        )
    if not prs and issue_state(issue) != "not_planned":
        lines.append(muted(":octicons-git-pull-request-16: No pull request fixes this yet"))
    block = '<div class="bug-status-block" markdown>\n\n' + "\n\n".join(lines) + "\n\n</div>\n"
    return "\n".join([block, *(render_diff(pr) for pr in prs)])


def issue_state(issue: dict) -> str:
    if issue["state"] == "OPEN":
        return "open"
    return "not_planned" if issue["stateReason"] == "NOT_PLANNED" else "closed"


def status_record(issue: dict, prs: list[dict]) -> dict:
    """The status the bugs index shows, read by scripts/bug_index.py."""
    return {
        "issue": {"number": issue["number"], "url": issue["url"], "state": issue_state(issue)},
        "prs": [{"number": pr["number"], "url": pr["url"], "state": pr_state(pr)} for pr in prs],
    }


def replace_block(text: str, block: str) -> str:
    full = f"{START}\n{block}\n{END}\n"
    if START in text:
        return re.sub(f"{re.escape(START)}.*?{re.escape(END)}\n", lambda _: full, text, flags=re.S)
    return re.sub(r"^(# .*\n)", lambda m: f"{m.group(1)}\n{full}", text, count=1, flags=re.M)


def update_page(page: Path) -> dict | None:
    text = page.read_text()
    match = ISSUE_RE.search(text)
    if not match:
        return None
    repo, number = match.group(1), int(match.group(2))
    owner, name = repo.split("/")
    issue = graphql({"owner": owner, "name": name, "number": number})
    prs = linked_prs(issue)
    page.write_text(replace_block(text, render_block(repo, issue, prs)))
    return status_record(issue, prs)


def main() -> int:
    if "GITHUB_TOKEN" not in os.environ:
        print("GITHUB_TOKEN is not set", file=sys.stderr)
        return 1
    statuses: dict[str, dict] = {}
    failed = False
    for page in sorted(BUGS.glob("*.md")):
        if page.name == "index.md":
            continue
        try:
            result = update_page(page)
        except (urllib.error.URLError, RuntimeError, KeyError) as err:
            print(f"bug status failed for {page.name}: {err}", file=sys.stderr)
            failed = True
            continue
        if result:
            statuses[page.stem] = result
    if failed:
        return 1
    STATUS_FILE.write_text(json.dumps(statuses, indent=2, sort_keys=True) + "\n")
    print(f"updated {len(statuses)} pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
