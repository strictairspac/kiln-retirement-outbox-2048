export const States = Object.freeze({
  queued: "等待执行", running: "回放中", done: "已完成", failed: "执行失败", revoked: "已撤回作废",
});

export const Actions = Object.freeze({
  create_case: "登记资料", enqueue: "提交执行", done: "执行完成", failed: "执行失败",
  review: "复核签署", revoke: "撤回批次",
});
