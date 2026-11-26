// 前端真实 DOM 渲染冒烟测试：jsdom + fetch 桩，验证撤回交互与入口禁用。
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body><div id='app'></div></body></html>", {
  url: "http://localhost/",
});
const { window } = dom;
globalThis.window = window;
globalThis.document = window.document;
globalThis.sessionStorage = window.sessionStorage;
globalThis.location = window.location;
globalThis.Event = window.Event;
globalThis.Node = window.Node;
globalThis.HTMLElement = window.HTMLElement;
globalThis.AbortController = AbortController;

const SRC = "/workspace/gb-6115/frontend/src";
const { runsPage } = await import(`${SRC}/pages/runs.js`);
const { casesPage } = await import(`${SRC}/pages/cases.js`);
const { status } = await import(`${SRC}/components/common/status.js`);

const config = {
  title: "测试台", modules: ["交接台", "退役批次", "外盒回放", "证书回执"],
  parameter_label: "租期（秒）", default_parameter: 12, max_parameter: 300,
  unit: "退役卷", fixture: "fixture.json",
};
const user = { role: "operator" };
const reviewer = { role: "reviewer" };

const cases = [
  { id: 1, code: "C-1", title: "资料一", description: "d", payload: { x: 1 }, created_by: "operator" },
  { id: 2, code: "C-2", title: "资料二", description: "d", payload: { x: 2 }, created_by: "operator" },
];
const runs = [
  { id: 101, case_id: 1, case_title: "资料一", status: "queued", parameter: 12, result: null, created_at: 1700000000 },
  { id: 102, case_id: 1, case_title: "资料一", status: "running", parameter: 12, result: null, created_at: 1700000001 },
  { id: 103, case_id: 1, case_title: "资料一", status: "revoked", parameter: 12, result: null, revoked_by: "operator", revoked_at: 1700000002, created_at: 1700000000 },
  { id: 104, case_id: 2, case_title: "资料二", status: "done", parameter: 12, result: { summary: "ok" }, created_at: 1700000003 },
];

const calls = [];
globalThis.fetch = async (url, opts = {}) => {
  calls.push({ url, method: opts.method || "GET" });
  const path = url.replace("/api", "");
  if (opts.method === "POST" && path.endsWith("/revoke")) {
    const id = Number(path.split("/")[2]);
    return { ok: true, status: 200, json: async () => ({ ...runs.find(r => r.id === id), status: "revoked" }) };
  }
  if (path === "/runs") return { ok: true, status: 200, json: async () => runs };
  if (path === "/cases") return { ok: true, status: 200, json: async () => cases };
  if (path.startsWith("/runs/")) {
    const id = Number(path.split("/")[2]);
    return { ok: true, status: 200, json: async () => runs.find(r => r.id === id) };
  }
  return { ok: true, status: 200, json: async () => null };
};

let failures = 0;
const check = (name, cond) => {
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}`);
  if (!cond) failures++;
};

// --- 状态文案 ---
check("revoked 状态渲染为「已撤回作废」", status("revoked").textContent === "已撤回作废");
check("running 状态渲染为「回放中」", status("running").textContent === "回放中");

// --- 批次页：操作员看到撤回按钮，复核员看不到 ---
const runsView = await runsPage(config, { id: null }, new AbortController().signal, user);
document.getElementById("app").replaceChildren(runsView);
const revokeButtons = [...document.querySelectorAll(".revoke-btn")];
// 详情区 1 个（最新 queued 批次）+ 批次表中 queued/running 各 1 个 = 3
check("操作员在批次页看到撤回按钮（详情+表格共 3 个）", revokeButtons.length === 3);

const reviewView = await runsPage(config, { id: null }, new AbortController().signal, reviewer);
const reviewRoot = document.createElement("div");
reviewRoot.append(reviewView);
check("复核员看不到撤回按钮", reviewRoot.querySelectorAll(".revoke-btn").length === 0);

// --- 点击撤回：确认后调用接口并触发刷新事件 ---
window.confirm = () => true;
let refreshed = false;
window.addEventListener("hashchange", () => { refreshed = true; }, { once: true });
revokeButtons[0].click();
await new Promise(r => setTimeout(r, 30));
check("点击撤回调用 POST /revoke", calls.some(c => c.method === "POST" && c.url.endsWith("/runs/101/revoke")));
check("撤回成功后派发 hashchange 触发页面刷新", refreshed);

// --- 撤回被拒时错误就近展示，不刷新 ---
globalThis.fetch = async (url, opts = {}) => {
  const path = url.replace("/api", "");
  if (opts.method === "POST" && path.includes("/revoke")) {
    return { ok: false, status: 409, json: async () => ({ detail: "批次已出具回执，不能撤回" }) };
  }
  if (path === "/cases") return { ok: true, status: 200, json: async () => cases };
  if (path === "/runs" || path.startsWith("/runs/")) {
    if (path === "/runs") return { ok: true, status: 200, json: async () => runs };
    const id = Number(path.split("/")[2]);
    return { ok: true, status: 200, json: async () => runs.find(r => r.id === id) };
  }
  return { ok: true, status: 200, json: async () => null };
};
const freshView = await runsPage(config, { id: null }, new AbortController().signal, user);
const freshRoot = document.createElement("div");
freshRoot.append(freshView);
const btn = freshRoot.querySelector(".revoke-btn");
refreshed = false;
window.addEventListener("hashchange", () => { refreshed = true; }, { once: true });
btn.click();
await new Promise(r => setTimeout(r, 30));
check("撤回被拒时展示错误信息", freshRoot.querySelector(".revoke-feedback").textContent.includes("不能撤回"));
check("撤回被拒时不触发刷新", refreshed === false);

// --- 资料页：有撤回批次的旧入口禁用提交，并显示退役批次与提示 ---
const casesView = await casesPage(config, user, { id: 1 });
const casesRoot = document.createElement("div");
casesRoot.append(casesView);
check("旧入口禁用：不再渲染提交表单", casesRoot.querySelector(".queue-form") === null);
check("显示入口作废提示", casesRoot.textContent.includes("不能再提交新批次"));
check("渲染退役批次区块", casesRoot.textContent.includes("退役批次"));
check("退役批次中可撤回的活跃批次有按钮", casesRoot.querySelectorAll(".revoke-btn").length === 2);

// --- 资料页：未撤回的资料仍可提交 ---
const openView = await casesPage(config, user, { id: 2 });
const openRoot = document.createElement("div");
openRoot.append(openView);
check("未撤回资料保留提交表单", openRoot.querySelector(".queue-form") !== null);

process.exit(failures === 0 ? 0 : 1);
