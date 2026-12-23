// Bugs found table: category pills, search over library and title, expandable library groups.
function setupBugTable(root) {
  if (root.dataset.ready) return;
  root.dataset.ready = "true";
  const pills = [...root.querySelectorAll(".tp-pill")];
  const search = root.querySelector(".tp-search");
  const empty = root.querySelector(".tp-empty");
  let category = "all";

  const setExpanded = (group, open) => {
    group.querySelector(".tp-head").setAttribute("aria-expanded", String(open));
    for (const row of group.querySelectorAll(".tp-child")) row.hidden = !open;
  };

  const inCategory = (row) =>
    category === "all" || (category === "fixed" ? row.dataset.fixed === "true" : row.dataset.cat === category);

  const apply = () => {
    const query = search.value.trim().toLowerCase();
    const filtering = category !== "all" || query !== "";
    let shown = 0;
    for (const group of root.querySelectorAll(".tp-group")) {
      const rows = [...group.querySelectorAll(".tp-bug")];
      const matches = rows.filter(
        (row) => inCategory(row) && row.dataset.search.includes(query),
      );
      group.hidden = matches.length === 0;
      shown += matches.length;
      const head = group.querySelector(".tp-head");
      if (!head) continue;
      const label = head.querySelector(".tp-count-label");
      label.textContent = `${filtering ? matches.length : label.dataset.total} bugs`;
      if (filtering) {
        head.setAttribute("aria-expanded", "true");
        for (const row of rows) row.hidden = !matches.includes(row);
      } else {
        setExpanded(group, group.dataset.open === "true");
      }
    }
    empty.hidden = shown > 0;
  };

  for (const pill of pills) {
    pill.addEventListener("click", () => {
      category = pill.dataset.filter;
      for (const other of pills) other.setAttribute("aria-pressed", String(other === pill));
      apply();
    });
  }
  search.addEventListener("input", apply);

  root.addEventListener("click", (event) => {
    if (event.target.closest("a")) return;
    const head = event.target.closest(".tp-head");
    if (head) {
      const group = head.closest(".tp-group");
      const open = head.getAttribute("aria-expanded") !== "true";
      group.dataset.open = String(open);
      setExpanded(group, open);
      return;
    }
    const row = event.target.closest(".tp-bug");
    if (row) row.querySelector(".tp-title a").click();
  });
  root.addEventListener("keydown", (event) => {
    const head = event.target.closest(".tp-head");
    if (head && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      head.click();
    }
  });
}

function setupBugTables() {
  for (const root of document.querySelectorAll(".tp-bugs")) setupBugTable(root);
}

// Instant navigation swaps the page without a reload; document$ fires on every page.
if (typeof document$ !== "undefined") document$.subscribe(setupBugTables);
else document.addEventListener("DOMContentLoaded", setupBugTables);
