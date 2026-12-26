"use strict";

const fold = document.querySelector("#fold");
const versionRows = document.querySelectorAll(".version");
if (versionRows.length) {
  fold.hidden = false;
  fold.addEventListener("click", () => {
    const hide = fold.getAttribute("aria-expanded") === "true";
    versionRows.forEach(row => { row.hidden = hide; });
    fold.setAttribute("aria-expanded", String(!hide));
    fold.textContent = hide ? "展开版本" : "收起版本";
  });
}

const chooser = document.querySelector("#choose");
const rounds = document.querySelectorAll(".round");
function selectRound() {
  rounds.forEach((round, i) => { round.hidden = i !== chooser.selectedIndex; });
}
if (rounds.length > 1) {
  chooser.hidden = false;
  chooser.addEventListener("change", selectRound);
  selectRound();
}

const runFilter = document.querySelector("#run-filter");
const runs = document.querySelectorAll(".watch");
function filterRuns() {
  runs.forEach(row => {
    row.hidden = !!runFilter.value && !row.dataset.states.split(" ").includes(runFilter.value);
  });
}
if (runFilter) {
  runFilter.hidden = false;
  runFilter.addEventListener("change", filterRuns);
  filterRuns();
}

function followLink() {
  const target = document.getElementById(location.hash.slice(1));
  if (!target) return;
  const watch = target.closest(".watch");
  if (watch) {
    if (watch.hidden) {
      runFilter.value = "";
      filterRuns();
    }
    watch.querySelector("details").open = true;
  }
  const detail = target.closest("details");
  if (detail) detail.open = true;
  if (target.matches(".bookgroup, #versions")) {
    target.querySelectorAll("details").forEach(detail => { detail.open = true; });
  }
  if (target.id === "review") {
    const latest = target.querySelector("details:last-child");
    if (latest) latest.open = true;
  }
  target.scrollIntoView({block: "start"});
}
window.addEventListener("hashchange", followLink);
document.addEventListener("click", event => {
  const link = event.target.closest("a");
  if (link && link.hash && link.hash === location.hash) followLink();
});
followLink();

const draftData = document.getElementById("draft-data");
if (draftData) {
  const form = document.querySelector("#correction");
  const original = JSON.parse(draftData.textContent);
  const output = form.querySelector("output");
  const idPattern = "[A-Za-z0-9][A-Za-z0-9_.\\-]{0,79}";
  for (const input of form.querySelectorAll("input")) input.pattern = idPattern;
  for (const field of form.querySelectorAll("fieldset")) {
    const {run, decision} = field.elements;
    run.addEventListener("change", () => {
      const link = original.manifest.allocations.find(
        row => row.execution_id === field.dataset.id && row.run_id === run.value);
      decision.value = link ? link.decision_id : "";
      decision.readOnly = Boolean(link);
    });
  }
  form.addEventListener("input", () => { output.textContent = ""; });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const {manifest, gaps} = JSON.parse(draftData.textContent);
    const runs = new Map(manifest.runs.map(row => [row.run_id, row]));
    for (const field of form.querySelectorAll("fieldset")) {
      const {run, decision, order} = field.elements;
      const id = field.dataset.id;
      const selected = runs.get(run.value);
      const previous = manifest.allocations.find(row => {
        const prior = runs.get(row.run_id);
        return row.execution_id === id && prior.strategy_id === selected.strategy_id &&
               prior.version === selected.version;
      });
      if (previous && previous.run_id !== run.value) {
        output.textContent = "同一笔成交的同一策略版本已有分配，请核对原运行编号。";
        return;
      }
      if (previous) {
        previous.quantity = gaps[id].increments[run.value];
      } else {
        manifest.allocations.push({execution_id: id, run_id: run.value,
          decision_id: decision.value, order_id: order.value, quantity: gaps[id].missing});
      }
    }
    const blob = new Blob([JSON.stringify(manifest, null, 2) + "\n"], {type: "application/json"});
    const download = document.createElement("a");
    download.href = URL.createObjectURL(blob);
    download.download = "corrected-allocations.json";
    download.click();
    setTimeout(() => URL.revokeObjectURL(download.href), 1000);
    output.textContent = "已生成更正文件。请核对归属后按下方步骤提交复核。";
  });
  form.querySelector("button").hidden = false;
}
