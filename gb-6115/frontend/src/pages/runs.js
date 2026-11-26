import { api } from "../api/workbench.js";
import { revokeButton } from "../components/common/revoke.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { status } from "../components/common/status.js";
import { table } from "../components/common/table.js";
import { poll } from "../hooks/poll.js";
import { el } from "../utils/dom.js";
import { time } from "../utils/format.js";

const ACTIVE_STATES = ["queued", "running"];

function reportState(run, user) {
  const operator = user.role === "operator";
  const revocable = operator && ACTIVE_STATES.includes(run.status);
  const hint = run.status === "queued"
    ? "后台正在排队，页面会自动更新。"
    : run.status === "running"
      ? "回放进行中，撤回不用等回放结束，批次随即作废。"
      : run.status === "revoked"
        ? `批次已撤回作废（${run.revoked_by || "—"}），可重新登记资料后再提交。`
        : run.failure || run.result?.summary;
  return el("div", {class: "stack", id: "run-state"}, status(run.status),
    el("p", {}, hint),
    revocable ? revokeButton(run) : null,
    run.status === "done" ? el("a", {class: "button", href: `#evidence/${run.id}`}, "查看业务证据") : null);
}

export async function runsPage(config, route, signal, user) {
  const items = await api.runs();
  const latest = route.id ? await api.run(route.id, signal) : items[0];
  const detail = latest ? reportState(latest, user) : empty("进入资料页，选用一个业务样本并提交执行。");
  async function refresh() {
    try {
      const next = await api.run(latest.id, signal);
      if (!signal.aborted) {
        detail.replaceChildren(...reportState(next, user).childNodes);
        const badge = document.querySelector(`[data-run="${next.id}"] .status`);
        if (badge) badge.replaceWith(status(next.status));
      }
      return ACTIVE_STATES.includes(next.status);
    } catch (error) {
      if (!signal.aborted) detail.append(el("p", {role: "alert"}, error.message));
      return false;
    }
  }
  if (latest && ACTIVE_STATES.includes(latest.status)) poll(refresh, signal);
  return el("div", {class: "page"},
    pageHeading(config.modules[2], config.parameter_label),
    latest ? section(latest.case_title, detail) : detail,
    section("执行批次", items.length ? table(["资料", "编号", "参数", "状态", "提交时间", "操作"],
      items.map(run => [el("a", {"data-run": run.id, href: `#runs/${run.id}`}, run.case_title), run.id,
        run.parameter, el("span", {"data-run": run.id}, status(run.status)), time(run.created_at),
        user.role === "operator" && ACTIVE_STATES.includes(run.status) ? revokeButton(run, {compact: true}) : "—"]),
      "执行批次") :
      empty("暂无执行记录。")));
}
