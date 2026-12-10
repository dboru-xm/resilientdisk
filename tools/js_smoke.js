// 无浏览器环境下的 HTML/JS 冒烟检查：
// 从报告里取出内联脚本，用最小 DOM/Canvas 桩执行一遍，确认渲染逻辑不抛异常、
// 确实产生绘制调用，并验证“按路径过滤文件”能改变二维视图行数。
// 用法: node tools/js_smoke.js demo/report-scan1.html

const fs = require("fs");
const vm = require("vm");

const file = process.argv[2];
if (!file) {
  console.error("用法: node tools/js_smoke.js <report.html>");
  process.exit(2);
}
const html = fs.readFileSync(file, "utf8");
const match = html.match(/<script>([\s\S]*)<\/script>/);
if (!match) {
  console.error("未找到内联脚本");
  process.exit(2);
}
const code = match[1];

let fillRects = 0;
let fillTexts = 0;
let strokes = 0;

const ctx = new Proxy(
  {},
  {
    get(_target, prop) {
      if (prop === "measureText") return () => ({ width: 80 });
      if (prop === "canvas") return null;
      return () => {
        if (prop === "fillRect") fillRects += 1;
        if (prop === "fillText") fillTexts += 1;
        if (prop === "strokeRect") strokes += 1;
      };
    },
    set() {
      return true;
    },
  }
);

const rect = { width: 1200, height: 600, left: 0, top: 0, right: 1200, bottom: 600 };

function makeEl(tag) {
  const element = {
    tagName: String(tag).toUpperCase(),
    style: {},
    classList: { add() {}, remove() {}, toggle() {} },
    children: [],
    clientWidth: 1200,
    clientHeight: 600,
    width: 0,
    height: 0,
    value: "",
    textContent: "",
    _listeners: {},
    addEventListener(type, handler) {
      this._listeners[type] = handler;
    },
    appendChild(child) {
      this.children.push(child);
    },
    getContext() {
      return ctx;
    },
    getBoundingClientRect() {
      return rect;
    },
    querySelectorAll() {
      return [];
    },
    set innerHTML(value) {
      this._html = value;
      if (value === "" && String(tag).toLowerCase() !== "tr") {
        this.children = [];
      }
    },
    get innerHTML() {
      return this._html || "";
    },
  };
  if (String(tag).toLowerCase() === "tr") {
    element.children = [makeEl("td"), makeEl("td"), makeEl("td"), makeEl("td")];
  }
  return element;
}

const byId = new Map();
const document = {
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeEl("div"));
    return byId.get(id);
  },
  createElement(tag) {
    return makeEl(tag);
  },
  querySelectorAll() {
    return [];
  },
};
const window = { devicePixelRatio: 1, addEventListener() {} };

try {
  vm.runInNewContext(code, { document, window, console, Math, JSON, Number, String, Array, Object });
} catch (error) {
  console.error("JS 运行失败:", error && error.stack ? error.stack : error);
  process.exit(1);
}

const fileBody = byId.get("fileBody");
const totalRows = fileBody ? fileBody.children.length : 0;
if (fillRects < 5 || totalRows < 1) {
  console.error(`渲染调用异常: fillRect=${fillRects}, 文件行=${totalRows}`);
  process.exit(1);
}

let filteredRows = totalRows;
const filter = byId.get("filter");
if (filter && filter._listeners.input) {
  filter.value = process.argv[3] || "录音";
  filter._listeners.input();
  filteredRows = fileBody.children.length;
  if (filteredRows >= totalRows) {
    console.error(`过滤未生效: 过滤前 ${totalRows} 行, 过滤后 ${filteredRows} 行`);
    process.exit(1);
  }
}

console.log(
  `${file}: fillRect=${fillRects} fillText=${fillTexts} strokeRect=${strokes} ` +
    `文件行=${totalRows} 过滤后=${filteredRows}`
);
