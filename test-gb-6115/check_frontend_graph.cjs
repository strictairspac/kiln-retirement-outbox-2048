// 静态校验前端模块图：相对导入路径存在，且具名导入都有对应导出。
const fs = require("fs");
const path = require("path");

const root = "/workspace/gb-6115/frontend/src";
const files = [];
(function walk(dir) {
  for (const name of fs.readdirSync(dir)) {
    const p = path.join(dir, name);
    if (fs.statSync(p).isDirectory()) walk(p);
    else if (p.endsWith(".js")) files.push(p);
  }
})(root);

const exportNames = new Map();
for (const file of files) {
  const src = fs.readFileSync(file, "utf8");
  const names = new Set();
  for (const m of src.matchAll(/export\s+(?:async\s+)?function\s+([A-Za-z0-9_$]+)/g)) names.add(m[1]);
  for (const m of src.matchAll(/export\s+const\s+([A-Za-z0-9_$]+)/g)) names.add(m[1]);
  for (const m of src.matchAll(/export\s+class\s+([A-Za-z0-9_$]+)/g)) names.add(m[1]);
  for (const m of src.matchAll(/export\s*\{([^}]*)\}/g)) {
    for (let raw of m[1].split(",")) {
      raw = raw.trim();
      if (!raw) continue;
      names.add(raw.split(/\s+as\s+/).pop().trim());
    }
  }
  if (/export\s+default/.test(src)) names.add("default");
  exportNames.set(file, names);
}

let problems = 0;
for (const file of files) {
  const src = fs.readFileSync(file, "utf8");
  const importRe = /import\s+(?:([A-Za-z0-9_$]+)\s*,?\s*)?(?:\{([^}]*)\})?\s*from\s*["']([^"']+)["']/g;
  let m;
  while ((m = importRe.exec(src))) {
    const [, defaultImport, named, spec] = m;
    if (!spec.startsWith(".")) continue; // 裸模块说明符跳过
    const resolved = path.resolve(path.dirname(file), spec);
    const target = resolved.endsWith(".js") ? resolved : resolved + ".js";
    if (!fs.existsSync(target)) {
      console.error(`MISSING FILE: ${file} -> ${spec} (${target})`);
      problems++;
      continue;
    }
    const available = exportNames.get(target);
    if (defaultImport && !available.has("default")) {
      console.error(`NO DEFAULT EXPORT: ${file} imports default from ${spec}`);
      problems++;
    }
    if (named) {
      for (let raw of named.split(",")) {
        raw = raw.trim();
        if (!raw) continue;
        const name = raw.split(/\s+as\s+/)[0].trim();
        if (!available.has(name)) {
          console.error(`NO NAMED EXPORT '${name}': ${file} -> ${spec}`);
          problems++;
        }
      }
    }
  }
}
console.log(problems === 0 ? `module graph ok (${files.length} files)` : `${problems} problem(s)`);
process.exit(problems === 0 ? 0 : 1);
