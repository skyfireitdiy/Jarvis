// Jarvis Desktop 渲染层：分屏树 + 固定 Jarvis 格 + 浏览器格（多标签）。
// 纯 DOM 实现，不依赖框架。每个 webview 是独立的 Chromium 实例，可加载任意站点。
//
// 数据模型：
//   Node = { type: 'leaf', id, fixed, tabs: [Tab], activeTabId }
//        | { type: 'split', id, dir: 'row'|'column', ratio, children: [Node, Node] }
//   Tab  = { id, url, title }
// 固定格（fixed=true）只有一个不可导航的 Jarvis tab，不渲染工具栏。

const app = document.getElementById("app");

const STORAGE_KEY = "jarvis.desktop.layout.v1";
const DEFAULT_HOME = "https://www.bing.com";

let jarvisUrl = "http://127.0.0.1:4173";
let nextId = 1;
const uid = (p) => `${p}-${nextId++}`;

// ===== 状态 =====
let root = null;

// ===== 工具 =====
function normalizeUrl(input) {
  const s = String(input || "").trim();
  if (!s) return "";
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) return s;
  if (/^(about|data|file):/i.test(s)) return s;
  if (/^localhost(:\d+)?(\/|$)/i.test(s) || /^\d+\.\d+\.\d+\.\d+(:\d+)?/.test(s)) {
    return "http://" + s;
  }
  if (/^[\w-]+(\.[\w-]+)+(\/|$|\?|#|:)/.test(s)) return "https://" + s;
  // 当作搜索词
  return "https://www.bing.com/search?q=" + encodeURIComponent(s);
}

function hostOf(url) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

// ===== 节点工厂 =====
function makeBrowserLeaf() {
  const tab = { id: uid("tab"), url: "", title: "新标签页" };
  return { type: "leaf", id: uid("leaf"), fixed: false, tabs: [tab], activeTabId: tab.id };
}
function makeFixedLeaf() {
  const tab = { id: uid("tab"), url: jarvisUrl, title: "Jarvis" };
  return { type: "leaf", id: uid("leaf"), fixed: true, tabs: [tab], activeTabId: tab.id };
}

// ===== 分屏树操作 =====
function findLeaf(node, id) {
  if (!node) return null;
  if (node.type === "leaf") return node.id === id ? node : null;
  for (const c of node.children) {
    const r = findLeaf(c, id);
    if (r) return r;
  }
  return null;
}
function findParent(node, id) {
  if (!node || node.type === "leaf") return null;
  for (const c of node.children) {
    if (c.id === id) return node;
    const r = findParent(c, id);
    if (r) return r;
  }
  return null;
}

// 把 targetLeaf 替换为 split(targetLeaf, newLeaf)
function splitLeaf(targetId, dir, newLeaf) {
  const target = findLeaf(root, targetId);
  if (!target) return;
  const split = {
    type: "split",
    id: uid("split"),
    dir,
    ratio: 0.5,
    children: [target, newLeaf],
  };
  const parent = findParent(root, targetId);
  if (!parent) {
    root = split;
  } else {
    const idx = parent.children.findIndex((c) => c.id === targetId);
    parent.children[idx] = split;
  }
  render();
  persist();
}

// 关闭某叶子（固定格不可关；唯一叶子不可关）
function closeLeaf(leafId) {
  const leaf = findLeaf(root, leafId);
  if (!leaf || leaf.fixed) return;
  const parent = findParent(root, leafId);
  if (!parent) return; // 唯一叶子
  const idx = parent.children.findIndex((c) => c.id === leafId);
  const sibling = parent.children[1 - idx];
  const grand = findParent(root, parent.id);
  if (!grand) {
    root = sibling;
  } else {
    const gi = grand.children.findIndex((c) => c.id === parent.id);
    grand.children[gi] = sibling;
  }
  render();
  persist();
}

function setRatio(splitId, ratio) {
  const node = findSplit(root, splitId);
  if (node) {
    node.ratio = Math.max(0.1, Math.min(0.9, ratio));
    persist();
  }
}
function findSplit(node, id) {
  if (!node || node.type === "leaf") return null;
  if (node.id === id) return node;
  for (const c of node.children) {
    const r = findSplit(c, id);
    if (r) return r;
  }
  return null;
}

// ===== 渲染 =====
function render() {
  app.innerHTML = "";
  app.appendChild(renderNode(root));
}

function renderNode(node) {
  if (node.type === "leaf") return renderLeaf(node);
  return renderSplit(node);
}

function renderSplit(node) {
  const el = document.createElement("div");
  el.className = "split " + node.dir;
  const [a, b] = node.children;
  const first = renderNode(a);
  const splitter = document.createElement("div");
  splitter.className = "splitter";
  const second = renderNode(b);
  const isRow = node.dir === "row";
  first.style.flex = `${node.ratio} 1 0`;
  second.style.flex = `${1 - node.ratio} 1 0`;
  el.appendChild(first);
  el.appendChild(splitter);
  el.appendChild(second);
  attachSplitterDrag(splitter, el, node, isRow);
  return el;
}

function attachSplitterDrag(splitter, container, node, isRow) {
  splitter.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const rect = container.getBoundingClientRect();
    const total = isRow ? rect.width : rect.height;
    const start = isRow ? e.clientX : e.clientY;
    const startRatio = node.ratio;
    const onMove = (ev) => {
      const cur = isRow ? ev.clientX : ev.clientY;
      const ratio = startRatio + (cur - start) / total;
      node.ratio = Math.max(0.1, Math.min(0.9, ratio));
      const [a, b] = container.children;
      a.style.flex = `${node.ratio} 1 0`;
      b.style.flex = `${1 - node.ratio} 1 0`;
    };
    const onUp = () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      persist();
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function renderLeaf(leaf) {
  const el = document.createElement("div");
  el.className = "leaf" + (leaf.fixed ? " fixed" : "");
  el.dataset.leafId = leaf.id;

  if (!leaf.fixed) {
    el.appendChild(renderToolbar(leaf));
  }

  const body = document.createElement("div");
  body.className = "leaf-body";
  for (const tab of leaf.tabs) {
    body.appendChild(renderWebview(leaf, tab));
  }
  el.appendChild(body);

  // 叶片操作按钮（分割/关闭），固定格不显示关闭
  const actions = document.createElement("div");
  actions.className = "leaf-actions";
  actions.appendChild(iconBtn("◫", "水平分割", () => splitLeaf(leaf.id, "row", makeBrowserLeaf())));
  actions.appendChild(iconBtn("⬓", "垂直分割", () => splitLeaf(leaf.id, "column", makeBrowserLeaf())));
  if (!leaf.fixed) {
    actions.appendChild(iconBtn("✕", "关闭此格", () => closeLeaf(leaf.id)));
  }
  el.appendChild(actions);

  return el;
}

function iconBtn(text, title, onClick) {
  const b = document.createElement("button");
  b.textContent = text;
  b.title = title;
  b.addEventListener("click", onClick);
  return b;
}

function renderToolbar(leaf) {
  const bar = document.createElement("div");
  bar.className = "leaf-toolbar";

  // 标签栏
  const tabBar = document.createElement("div");
  tabBar.className = "tab-bar";
  for (const tab of leaf.tabs) {
    const t = document.createElement("div");
    t.className = "tab" + (tab.id === leaf.activeTabId ? " active" : "");
    const title = document.createElement("span");
    title.className = "tab-title";
    title.textContent = tab.title || hostOf(tab.url) || "新标签页";
    t.appendChild(title);
    t.addEventListener("mousedown", (e) => {
      if (e.button === 0) activateTab(leaf, tab.id);
    });
    if (leaf.tabs.length > 1) {
      const close = document.createElement("span");
      close.className = "tab-close";
      close.textContent = "✕";
      close.addEventListener("mousedown", (e) => {
        e.stopPropagation();
        closeTab(leaf, tab.id);
      });
      t.appendChild(close);
    }
    tabBar.appendChild(t);
  }
  const newTab = document.createElement("div");
  newTab.className = "tab-new";
  newTab.textContent = "+";
  newTab.title = "新标签页";
  newTab.addEventListener("click", () => addTab(leaf));
  tabBar.appendChild(newTab);
  bar.appendChild(tabBar);

  // 导航栏
  const nav = document.createElement("div");
  nav.className = "nav-bar";
  const active = leaf.tabs.find((t) => t.id === leaf.activeTabId);
  const back = navBtn("←", "后退", () => navAction(leaf, "back"));
  const fwd = navBtn("→", "前进", () => navAction(leaf, "forward"));
  const reload = navBtn("⟳", "刷新", () => navAction(leaf, "reload"));
  const addr = document.createElement("input");
  addr.className = "address-input";
  addr.placeholder = "输入网址或搜索词，回车访问";
  addr.value = active ? active.url : "";
  addr.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const url = normalizeUrl(addr.value);
      if (url) navigate(leaf, url);
    }
  });
  addr.addEventListener("focus", () => addr.select());
  nav.appendChild(back);
  nav.appendChild(fwd);
  nav.appendChild(reload);
  nav.appendChild(addr);
  bar.appendChild(nav);

  return bar;
}

function navBtn(text, title, onClick) {
  const b = document.createElement("button");
  b.className = "nav-btn";
  b.textContent = text;
  b.title = title;
  b.addEventListener("click", onClick);
  return b;
}

function renderWebview(leaf, tab) {
  if (!tab.url) {
    // 空标签：显示地址输入占位
    const empty = document.createElement("div");
    empty.className = "empty-tab";
    if (tab.id !== leaf.activeTabId) empty.style.display = "none";
    const hint = document.createElement("div");
    hint.textContent = "输入网址开始浏览";
    const input = document.createElement("input");
    input.placeholder = "https://example.com";
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const url = normalizeUrl(input.value);
        if (url) navigate(leaf, url);
      }
    });
    empty.appendChild(hint);
    empty.appendChild(input);
    return empty;
  }

  const wv = document.createElement("webview");
  wv.setAttribute("src", tab.url);
  wv.setAttribute("allowpopups", "");
  if (tab.id !== leaf.activeTabId) wv.classList.add("hidden");

  wv.addEventListener("did-navigate", (e) => {
    tab.url = e.url;
    if (!tab.userTitle) tab.title = hostOf(e.url);
    syncLeafToolbar(leaf);
    persist();
  });
  wv.addEventListener("did-navigate-in-page", (e) => {
    if (e.isMainFrame) {
      tab.url = e.url;
      syncLeafToolbar(leaf);
      persist();
    }
  });
  wv.addEventListener("page-title-updated", (e) => {
    tab.title = e.title;
    tab.userTitle = true;
    syncLeafToolbar(leaf);
    persist();
  });
  // target=_blank / window.open 转为新标签
  wv.addEventListener("new-window", (e) => {
    e.preventDefault();
    addTab(leaf, e.url);
  });
  return wv;
}

// 标签操作
function activateTab(leaf, tabId) {
  leaf.activeTabId = tabId;
  render();
  persist();
}
function addTab(leaf, url) {
  const tab = { id: uid("tab"), url: url ? normalizeUrl(url) : "", title: "新标签页" };
  leaf.tabs.push(tab);
  leaf.activeTabId = tab.id;
  render();
  persist();
}
function closeTab(leaf, tabId) {
  const idx = leaf.tabs.findIndex((t) => t.id === tabId);
  if (idx < 0) return;
  leaf.tabs.splice(idx, 1);
  if (leaf.tabs.length === 0) {
    // 关掉最后一个标签：保留一个空标签
    const tab = { id: uid("tab"), url: "", title: "新标签页" };
    leaf.tabs.push(tab);
    leaf.activeTabId = tab.id;
  } else if (leaf.activeTabId === tabId) {
    leaf.activeTabId = leaf.tabs[Math.max(0, idx - 1)].id;
  }
  render();
  persist();
}
function navigate(leaf, url) {
  const tab = leaf.tabs.find((t) => t.id === leaf.activeTabId);
  if (!tab) return;
  tab.url = url;
  tab.title = hostOf(url);
  tab.userTitle = false;
  render();
  persist();
}
function navAction(leaf, action) {
  // 定位该格当前激活的 webview（非 hidden 的那个）执行导航
  const body = document.querySelector(`.leaf[data-leaf-id="${leaf.id}"] .leaf-body`);
  if (!body) return;
  const wvs = body.querySelectorAll("webview");
  let target = null;
  wvs.forEach((wv) => {
    if (!wv.classList.contains("hidden")) target = wv;
  });
  if (!target && wvs.length) target = wvs[0];
  if (!target) return;
  try {
    if (action === "back" && target.canGoBack()) target.goBack();
    else if (action === "forward" && target.canGoForward()) target.goForward();
    else if (action === "reload") target.reload();
  } catch {
    /* webview 未就绪 */
  }
}

// 地址栏/标题同步（不重建 DOM，避免 webview 重载）
function syncLeafToolbar(leaf) {
  const leafEl = document.querySelector(`.leaf[data-leaf-id="${leaf.id}"]`);
  if (!leafEl) return;
  const active = leaf.tabs.find((t) => t.id === leaf.activeTabId);
  const addr = leafEl.querySelector(".address-input");
  if (addr && active && document.activeElement !== addr) addr.value = active.url;
  const tabEls = leafEl.querySelectorAll(".tab .tab-title");
  leaf.tabs.forEach((tab, i) => {
    if (tabEls[i]) tabEls[i].textContent = tab.title || hostOf(tab.url) || "新标签页";
  });
}

// ===== 持久化 =====
function persist() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(serialize(root)));
  } catch {
    /* ignore */
  }
}

// 序列化：去掉 webview 实例，只保留结构
function serialize(node) {
  if (!node) return null;
  if (node.type === "leaf") {
    return {
      type: "leaf",
      id: node.id,
      fixed: node.fixed,
      activeTabId: node.activeTabId,
      tabs: node.tabs.map((t) => ({ id: t.id, url: t.url, title: t.title })),
    };
  }
  return {
    type: "split",
    id: node.id,
    dir: node.dir,
    ratio: node.ratio,
    children: node.children.map(serialize),
  };
}

function restore() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const data = JSON.parse(raw);
    if (!data) return null;
    // 固定格 URL 始终以当前 jarvisUrl 为准
    const fix = (n) => {
      if (!n) return null;
      if (n.type === "leaf") {
        if (n.fixed) {
          n.tabs = [{ id: n.tabs?.[0]?.id || uid("tab"), url: jarvisUrl, title: "Jarvis" }];
          n.activeTabId = n.tabs[0].id;
        }
        if (!Array.isArray(n.tabs) || n.tabs.length === 0) {
          n.tabs = [{ id: uid("tab"), url: "", title: "新标签页" }];
          n.activeTabId = n.tabs[0].id;
        }
        return n;
      }
      n.children = (n.children || []).map(fix);
      return n;
    };
    return fix(data);
  } catch {
    return null;
  }
}

// ===== 初始布局 =====
function defaultLayout() {
  // 左：固定 Jarvis 格；右：浏览器格
  return {
    type: "split",
    id: uid("split"),
    dir: "row",
    ratio: 0.5,
    children: [makeFixedLeaf(), makeBrowserLeaf()],
  };
}

// ===== 启动 =====
function boot() {
  const restored = restore();
  root = restored || defaultLayout();
  // 确保至少有一个固定 Jarvis 格
  if (!hasFixedLeaf(root)) {
    root = {
      type: "split",
      id: uid("split"),
      dir: "row",
      ratio: 0.5,
      children: [makeFixedLeaf(), root],
    };
  }
  render();
  persist();
  wireShellBridge();
}

function hasFixedLeaf(node) {
  if (!node) return false;
  if (node.type === "leaf") return !!node.fixed;
  return node.children.some(hasFixedLeaf);
}

// 接收主进程配置与 _blank 打开请求
function wireShellBridge() {
  if (!window.jarvisShell) return;
  window.jarvisShell.onConfig((cfg) => {
    if (cfg && cfg.jarvisUrl && cfg.jarvisUrl !== jarvisUrl) {
      jarvisUrl = cfg.jarvisUrl;
      // 更新固定格 URL 并重渲染
      const fixed = findAnyFixed(root);
      if (fixed) {
        fixed.tabs = [{ id: fixed.tabs[0]?.id || uid("tab"), url: jarvisUrl, title: "Jarvis" }];
        fixed.activeTabId = fixed.tabs[0].id;
        render();
        persist();
      }
    }
  });
  window.jarvisShell.onOpenUrl((url) => {
    // 交给当前聚焦的浏览器格新开标签；否则第一个浏览器格
    const leaf = findFocusedBrowserLeaf() || findFirstBrowserLeaf(root);
    if (leaf) addTab(leaf, url);
  });
}

function findAnyFixed(node) {
  if (!node) return null;
  if (node.type === "leaf") return node.fixed ? node : null;
  for (const c of node.children) {
    const r = findAnyFixed(c);
    if (r) return r;
  }
  return null;
}
function findFirstBrowserLeaf(node) {
  if (!node) return null;
  if (node.type === "leaf") return node.fixed ? null : node;
  for (const c of node.children) {
    const r = findFirstBrowserLeaf(c);
    if (r) return r;
  }
  return null;
}
function findFocusedBrowserLeaf() {
  const el = document.activeElement;
  if (!el) return null;
  const leafEl = el.closest && el.closest(".leaf");
  if (!leafEl) return null;
  const id = leafEl.dataset.leafId;
  const leaf = id ? findLeaf(root, id) : null;
  return leaf && !leaf.fixed ? leaf : null;
}

boot();
