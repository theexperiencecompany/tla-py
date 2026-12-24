#!/usr/bin/env python3
"""Build the Bugs found table (docs/bugs/index.md) and the homepage bug cards from the bug pages.

Reads each docs/bugs/<slug>.md frontmatter (library, stars, downloads, fix, category, logo,
featured), its title and first paragraph, plus docs/bugs/status.json from scripts/bug_status.py,
and rewrites the blocks between the bugs markers. A page with `withdrawn: <reason>` in its
frontmatter leaves the table and every count, and goes on the withdrawn list with its reason. Needs no network, so a new page shows up on the
next build. Exits non-zero, naming the page, when a page lacks a field the table needs.
"""

import html
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
BUGS = DOCS / "bugs"
ICONS = DOCS / "assets" / "icons"
LOGOS = DOCS / "assets" / "logos"
STATUS_FILE = BUGS / "status.json"
BUGS_BLOCK, WITHDRAWN_BLOCK = "bugs", "withdrawn"
CATEGORIES = ("correctness", "security", "performance", "crash")
DEFAULT_LOGO = "pypi"
CARD_SENTENCES = 2
REQUIRED = ("library", "stars", "downloads", "fix", "category")
MINUS = "\u2212"


@dataclass
class Bug:
    slug: str
    title: str
    summary: str
    library: str
    stars: int
    downloads: int | None
    fix_add: str
    fix_del: str
    category: str
    logo: str
    featured: bool
    withdrawn: str
    status: dict | None

    @property
    def fixed(self) -> bool:
        """Fixed upstream: a pull request merged, or the maintainers closed the issue as completed."""
        if not self.status:
            return False
        return self.status["issue"]["state"] == "closed" or any(pr["state"] == "merged" for pr in self.status["prs"])


def frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip().strip('"')
    return fields


def first_paragraph(text: str) -> str:
    body = text.split("<!-- status:end -->", 1)[-1] if "<!-- status:end -->" in text else text.split("\n# ", 1)[1]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    prose = [p for p in paragraphs if not p.startswith(("#", "<", "```", "???"))]
    return prose[0].replace("\n", " ") if prose else ""


def load(page: Path, statuses: dict) -> Bug:
    text = page.read_text()
    meta = frontmatter(text)
    missing = [key for key in REQUIRED if not meta.get(key)]
    if missing:
        raise ValueError(f"{page.name} has no {', '.join(missing)} in its frontmatter")
    if meta["category"] not in CATEGORIES:
        raise ValueError(f"{page.name}: category {meta['category']!r} is not one of {', '.join(CATEGORIES)}")
    title = re.search(r"^# (.+)$", text, re.M)
    if not title:
        raise ValueError(f"{page.name} has no # title")
    if title.group(1).rstrip().endswith("."):
        raise ValueError(f"{page.name}: the # title ends with a full stop")
    fix = re.fullmatch(rf"\+(\d+) {MINUS}(\d+)", meta["fix"])
    if not fix:
        raise ValueError(f"{page.name}: fix {meta['fix']!r} is not '+N {MINUS}M'")
    logo = meta.get("logo", DEFAULT_LOGO)
    if not (LOGOS / f"{logo}.svg").exists():
        raise ValueError(f"{page.name}: logo {logo!r} has no docs/assets/logos/{logo}.svg")
    return Bug(
        slug=page.stem,
        title=title.group(1).strip(),
        summary=first_paragraph(text),
        library=meta["library"],
        stars=int(meta["stars"]),
        downloads=int(meta["downloads"]) if meta["downloads"].isdigit() else None,
        fix_add=fix.group(1),
        fix_del=fix.group(2),
        category=meta["category"],
        logo=logo,
        featured=meta.get("featured") == "true",
        withdrawn=meta.get("withdrawn", ""),
        status=statuses.get(page.stem),
    )


def compact(n: int) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            return f"{n / size:.1f}".removesuffix(".0") + suffix
    return str(n)


def inline_code(text: str) -> str:
    """Escape prose for raw HTML, keeping its `code` spans."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text, quote=False))


def svg(path: Path, cls: str) -> str:
    raw = re.sub(r"<title>.*?</title>", "", path.read_text().strip())
    return raw.replace("<svg ", f'<svg class="{cls}" aria-hidden="true" fill="currentColor" ', 1)


def icon(name: str, state: str) -> str:
    return svg(ICONS / f"{name}-16.svg", f"tp-icon gh-{state}")


ISSUE_ICONS = {"open": ("issue-opened", "open"), "closed": ("issue-closed", "merged"), "not_planned": ("skip", "muted")}
PR_ICONS = {
    "open": ("git-pull-request", "open"),
    "merged": ("git-merge", "merged"),
    "closed": ("git-pull-request-closed", "closed"),
}


def status_cell(bug: Bug) -> str:
    if not bug.status:
        return '<span class="tp-muted">Not filed</span>'
    issue = bug.status["issue"]
    parts = [
        f'<a class="tp-ref" href="{issue["url"]}" title="Issue, {issue["state"].replace("_", " ")}">'
        f"{icon(*ISSUE_ICONS[issue['state']])}#{issue['number']}</a>"
    ]
    for pr in bug.status["prs"]:
        label = "merged" if pr["state"] == "merged" else f"#{pr['number']}"
        parts.append(
            f'<a class="tp-ref" href="{pr["url"]}" title="Pull request, {pr["state"]}">'
            f"{icon(*PR_ICONS[pr['state']])}{label}</a>"
        )
    return "".join(parts)


def fix_badge(bug: Bug) -> str:
    return f'<span class="fix-add">+{bug.fix_add}</span><span class="fix-del">{MINUS}{bug.fix_del}</span>'


def library_cell(bug: Bug) -> str:
    return f"{svg(LOGOS / f'{bug.logo}.svg', 'tp-logo')}<span>{html.escape(bug.library)}</span>"


def plain(text: str) -> str:
    """Prose without `code` marks, escaped for a title attribute."""
    return html.escape(text.replace("`", ""))


def numbers(bug: Bug) -> str:
    downloads = compact(bug.downloads) if bug.downloads is not None else '<span class="tp-muted">stdlib</span>'
    return f'<td class="tp-num">{compact(bug.stars)}</td><td class="tp-num">{downloads}</td>'


def bug_row(bug: Bug, href: str, child: bool) -> str:
    search = plain(f"{bug.library} {bug.title}".lower())
    first = '<td class="tp-lib"></td>' if child else f'<td class="tp-lib" title="{plain(bug.library)}">{library_cell(bug)}</td>'
    nums = "<td></td><td></td>" if child else numbers(bug)
    return (
        f'<tr class="tp-bug{" tp-child" if child else ""}" data-href="{href}{bug.slug}/" '
        f'data-cat="{bug.category}" data-fixed="{str(bug.fixed).lower()}" data-search="{search}"{" hidden" if child else ""}>'
        f'{first}<td class="tp-title"><a href="{href}{bug.slug}/" title="{plain(bug.title)}">'
        f"{inline_code(bug.title)}</a></td>"
        f'{nums}<td class="tp-num tp-fix">{fix_badge(bug)}</td><td class="tp-status">{status_cell(bug)}</td></tr>'
    )


def group_rows(library: list[Bug], href: str) -> str:
    if len(library) == 1:
        return f'<tbody class="tp-group">{bug_row(library[0], href, child=False)}</tbody>'
    head = library[0]
    chevron = svg(ICONS / "chevron-right-16.svg", "tp-chevron")
    header = (
        f'<tr class="tp-head" aria-expanded="false" tabindex="0"><td class="tp-lib" title="{plain(head.library)}">{library_cell(head)}</td>'
        f'<td class="tp-title">{chevron}<span class="tp-count-label" data-total="{len(library)}">'
        f"{len(library)} bugs</span></td>{numbers(head)}<td></td><td></td></tr>"
    )
    return f'<tbody class="tp-group tp-multi">{header}{"".join(bug_row(b, href, child=True) for b in library)}</tbody>'


def by_library(bugs: list[Bug]) -> list[list[Bug]]:
    groups: dict[str, list[Bug]] = {}
    for bug in bugs:
        groups.setdefault(bug.library, []).append(bug)
    return sorted(groups.values(), key=lambda g: (not any(b.fixed for b in g), -g[0].stars, g[0].library))


def filters(bugs: list[Bug]) -> str:
    counts = {cat: sum(b.category == cat for b in bugs) for cat in CATEGORIES}
    pills = [f'<button class="tp-pill" data-filter="all" aria-pressed="true">All <span>{len(bugs)}</span></button>']
    if fixed := sum(b.fixed for b in bugs):
        pills.append(f'<button class="tp-pill" data-filter="fixed" aria-pressed="false">Fixed upstream <span>{fixed}</span></button>')
    pills += [
        f'<button class="tp-pill" data-filter="{cat}" aria-pressed="false">{cat.capitalize()} <span>{n}</span></button>'
        for cat, n in sorted(counts.items(), key=lambda kv: -kv[1])
        if n
    ]
    search = (
        f'<label class="tp-search-field">{svg(ICONS / "search-16.svg", "tp-search-icon")}'
        '<input class="tp-search" type="search" placeholder="Search library or bug" aria-label="Search bugs"></label>'
    )
    return (
        f'<div class="tp-toolbar"><div class="tp-pills" role="group" aria-label="Category">{"".join(pills)}</div>'
        f"{search}</div>"
    )


def table(bugs: list[Bug]) -> str:
    head = (
        '<thead><tr><th>Library</th><th>Bug</th><th class="tp-num">Stars</th><th class="tp-num">Downloads/mo</th>'
        '<th class="tp-num">Fix</th><th>Status</th></tr></thead>'
    )
    body = "".join(group_rows(group, "") for group in by_library(bugs))
    cols = (
        '<colgroup><col class="tp-col-lib"><col><col class="tp-col-num"><col class="tp-col-num">'
        '<col class="tp-col-fix"><col class="tp-col-status"></colgroup>'
    )
    table_html = f'<table class="tp-table">{cols}{head}{body}</table>'
    return (
        f'<div class="tp-bugs">{filters(bugs)}<div class="tp-table-wrap">{table_html}'
        '<p class="tp-empty" hidden>No bug matches.</p></div></div>'
    )


def summary(bug: Bug) -> str:
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z`])", bug.summary)
    return " ".join(sentences[:CARD_SENTENCES])


def cards(bugs: list[Bug]) -> str:
    featured = sorted((b for b in bugs if b.featured), key=lambda b: -b.stars)
    items = "".join(
        f'<a class="tp-card" href="bugs/{b.slug}/"><span class="tp-card-head">{library_cell(b)}'
        f'<span class="tp-fix">{fix_badge(b)}</span></span>'
        f'<span class="tp-card-title">{inline_code(b.title)}</span>'
        f'<span class="tp-card-text" title="{plain(summary(b))}">{inline_code(summary(b))}</span></a>'
        for b in featured
    )
    more = len(bugs) - len(featured)
    return f'<div class="tp-cards">{items}</div>\n\n[View {more} more bugs](bugs/index.md){{ .tp-more }}'


def withdrawn_list(bugs: list[Bug]) -> str:
    return "\n".join(f"- **{b.library}**: [{b.title}]({b.slug}.md). {b.withdrawn}" for b in bugs)


def set_field(path: Path, key: str, value: int) -> None:
    """Rewrite one frontmatter line, which the theme override reads as page.meta."""
    text, found = re.subn(rf"^{key}: .*$", f"{key}: {value}", path.read_text(), count=1, flags=re.M)
    if not found:
        raise ValueError(f"{path.relative_to(DOCS)} has no {key}: line in its frontmatter")
    path.write_text(text)


def replace_block(path: Path, name: str, block: str) -> None:
    text = path.read_text()
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    if start not in text:
        raise ValueError(f"{path.relative_to(DOCS)} has no {start} marker")
    pattern = f"{re.escape(start)}.*?{re.escape(end)}"
    path.write_text(re.sub(pattern, lambda _: f"{start}\n{block}\n{end}", text, count=1, flags=re.S))


def main() -> int:
    statuses = json.loads(STATUS_FILE.read_text()) if STATUS_FILE.exists() else {}
    try:
        pages = [load(page, statuses) for page in sorted(BUGS.glob("*.md")) if page.name != "index.md"]
    except ValueError as err:
        print(f"bug index failed: {err}", file=sys.stderr)
        return 1
    bugs = [bug for bug in pages if not bug.withdrawn]
    withdrawn = [bug for bug in pages if bug.withdrawn]
    set_field(BUGS / "index.md", "bug_count", len(bugs))
    replace_block(BUGS / "index.md", BUGS_BLOCK, table(bugs))
    replace_block(BUGS / "index.md", WITHDRAWN_BLOCK, withdrawn_list(withdrawn))
    count = f'<span class="tp-count">{len(bugs)}</span>'
    replace_block(
        DOCS / "index.md",
        BUGS_BLOCK,
        f"## Bugs found {count} {{ #bugs-found }}\n\ntla-py found these bugs in Python libraries.\n\n" + cards(bugs),
    )
    print(f"indexed {len(bugs)} bugs, {len(withdrawn)} withdrawn")
    return 0


if __name__ == "__main__":
    sys.exit(main())
