import { api } from "../../api/workbench.js";
import { el } from "../../utils/dom.js";

/** 撤回按钮：确认后调用作废接口，成功则重新渲染当前页，失败在按钮旁提示。 */
export function revokeButton(run, {compact = false} = {}) {
  const issue = el("span", {class: "feedback revoke-feedback", role: "alert"});
  const button = el("button", {
    class: compact ? "quiet revoke-btn" : "revoke-btn",
    type: "button",
    onclick: async () => {
      if (!window.confirm(`确认撤回批次 #${run.id}？排队和回放中的批次将立即作废，且该资料不能再提交新批次。`)) {
        return;
      }
      button.disabled = true;
      issue.textContent = "";
      try {
        await api.revoke(run.id);
        window.dispatchEvent(new Event("hashchange"));
      } catch (error) {
        issue.textContent = error.message;
        button.disabled = false;
      }
    },
  }, "撤回作废");
  return el("span", {class: "revoke-action"}, button, issue);
}
