import { api } from "../api/workbench.js";
import { revokeButton } from "../components/common/revoke.js";
import { errorText, field } from "../components/common/fields.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { status } from "../components/common/status.js";
import { table } from "../components/common/table.js";
import { submit } from "../hooks/submit.js";
import { navigate } from "../router/router.js";
import { el } from "../utils/dom.js";
import { time } from "../utils/format.js";

const ACTIVE_STATES = ["queued", "running"];

function queueForm(config, selected) {
  const form = el("form", {class: "queue-form"},
    field(config.parameter_label, el("input", {
      name: "parameter", type: "number", min: 1, max: config.max_parameter, required: true, value: config.default_parameter,
    })),
    el("button", {type: "submit"}, "提交执行"), errorText());
  submit(form, async values => {
    const run = await api.enqueue(selected.id, {parameter: Number(values.get("parameter"))});
    navigate(`runs/${run.id}`);
  });
  return form;
}

function batchSection(config, selected, runs, operator) {
  const ownRuns = runs.filter(run => run.case_id === selected.id);
  if (!ownRuns.length) return null;
  const revoked = ownRuns.some(run => run.status === "revoked");
  const rows = ownRuns.map(run => [
    el("a", {href: `#runs/${run.id}`}, `#${run.id}`),
    run.parameter, status(run.status), time(run.created_at),
    operator && ACTIVE_STATES.includes(run.status) ? revokeButton(run, {compact: true}) : "—",
  ]);
  return section("退役批次",
    table(["编号", "参数", "状态", "提交时间", "操作"], rows, "退役批次"),
    revoked ? el("p", {class: "feedback", role: "alert"},
      "该资料已有撤回作废的批次，旧入口不能再提交新批次；请重新登记资料后执行。") : null);
}

function registration(config, selected) {
  const data = selected ? JSON.stringify(selected.payload, null, 2) : "{}";
  const form = el("form", {id: "case-form"},
    field("名称", el("input", {name: "title", required: true, minlength: 2, maxlength: 120, value: selected ? `${selected.title} · 复演` : ""})),
    field("说明", el("input", {name: "description", maxlength: 420, value: selected?.description || ""})),
    field(`${config.unit}内容`, el("textarea", {name: "payload", spellcheck: "false", required: true, rows: 12}, data),
      selected ? "可以保留演示数据，也可以编辑 JSON 后保存。" : "输入业务 JSON。"),
    errorText(), el("button", {type: "submit"}, "保存资料"));
  submit(form, async values => {
    let payload;
    try {
      payload = JSON.parse(values.get("payload"));
    } catch {
      throw new Error("资料 JSON 无法解析，请检查括号、引号和逗号");
    }
    const entry = await api.createCase({title: values.get("title"), description: values.get("description"), payload});
    navigate(`cases/${entry.id}`);
  });
  return form;
}

export async function casesPage(config, user, route) {
  const [cases, runs] = await Promise.all([api.cases(), api.runs()]);
  const selected = cases.find(item => item.id === route.id) ?? cases.at(-1);
  const operator = user.role === "operator";
  const batches = selected ? batchSection(config, selected, runs, operator) : null;
  const entryClosed = selected && runs.some(run => run.case_id === selected.id && run.status === "revoked");
  return el("div", {class: "page"},
    pageHeading(config.modules[1], `${config.unit} · ${config.fixture}`),
    section("资料目录", cases.length ? table(["编号", "名称", "说明", "操作"], cases.map(item =>
      [item.code, item.title, item.description,
        el("a", {href: `#cases/${item.id}`, "aria-current": item.id === selected?.id ? "true" : null}, "选用")]), "资料目录") :
      empty("这里还没有资料。")),
    el("div", {class: "split case-split"},
      section(selected ? selected.title : "等待选择资料", selected ?
        [el("p", {}, selected.description),
          operator ? (entryClosed ?
            el("p", {class: "feedback", role: "alert"}, "该资料入口已随撤回作废，不能再提交新批次，请登记新资料。") :
            queueForm(config, selected)) : empty("当前账号可查看此资料。"),
          batches,
          el("details", {}, el("summary", {}, "查看业务数据"), el("pre", {}, JSON.stringify(selected.payload, null, 2)))] :
        empty("先登记一条资料，再提交执行。")),
      operator ? section("登记新资料", registration(config, selected)) : null));
}
