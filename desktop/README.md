# Jarvis Desktop

Jarvis 桌面壳：**分屏浏览器 + 固定 Jarvis 面板**。

基于 Electron，每个分屏格是一个独立的 Chromium `webview`，可加载任意站点（不受 iframe 的
`X-Frame-Options` 限制）。其中一个格子固定为 Jarvis 前端，不可导航；其余格子是标准浏览器，
支持多标签、地址栏、前进/后退/刷新。

## 功能

- **分屏**：窗口可水平/垂直分割，拖拽分割条调整比例。
- **固定 Jarvis 格**：默认左侧，加载 Jarvis 前端，无地址栏/标签栏，不可关闭、不可导航离开。
- **浏览器格**：每格独立多标签（新建/切换/关闭）、地址栏（支持网址或搜索词）、前进/后退/刷新。
- **`target=_blank`**：自动转为壳内新标签，不弹系统浏览器窗口。
- **布局持久化**：分屏结构与各标签 URL 存 localStorage，重启恢复。

## 启动

```bash
cd desktop
npm install
npm start
```

启动前需先让 Jarvis 前端在运行（`jarvis-service run` 或 `npm run preview`）。

### 配置 Jarvis 前端地址

默认 `http://127.0.0.1:5173`（与 `jarvis_service/cli.py` 的 `DEFAULT_FRONTEND_PORT` 一致）。
可通过以下任一方式覆盖：

```bash
# 环境变量
JARVIS_FRONTEND_URL=http://192.168.1.10:5173 npm start
JARVIS_FRONTEND_HOST=192.168.1.10 JARVIS_FRONTEND_PORT=5173 npm start

# 命令行参数
npm start -- --jarvis-url=http://192.168.1.10:5173
```

## 操作

| 操作 | 方式 |
|---|---|
| 分割格子 | 鼠标悬停格子右上角 → `◫`（左右分）/ `⬓`（上下分） |
| 关闭格子 | 悬停 → `✕`（固定 Jarvis 格无此按钮） |
| 调整分屏比例 | 拖拽格子之间的分割条 |
| 新建标签 | 标签栏右侧 `+` |
| 切换标签 | 点击标签 |
| 关闭标签 | 标签上的 `✕`（最后一个标签关闭后保留空标签） |
| 导航 | 地址栏输入网址或搜索词回车 |
| 前进/后退/刷新 | 地址栏左侧 `←` `→` `⟳` |

## 目录结构

```text
desktop/
├── main.js        # 主进程：窗口、安全策略、配置下发、_blank 转发
├── preload.js     # 预加载：向 renderer 暴露最小 IPC 桥（jarvisShell）
├── index.html     # 渲染层入口
├── renderer.js    # 分屏树 + 固定格 + 浏览器格多标签（纯 DOM）
└── styles.css     # 布局与工具栏样式
```

## 安全说明

- `contextIsolation: true`、`nodeIntegration: false`：renderer 无 Node 能力。
- `preload` 只暴露 `onConfig` / `onOpenUrl` 两个只读桥接。
- 固定 Jarvis 格不渲染导航控件，避免误操作离开。

## 已知限制 / 后续

- 当前用 `<webview>` 标签实现（开发快、工具栏为普通 DOM）；后续如需更好性能可迁移到
  `WebContentsView`。
- 所有浏览器格共享默认会话（登录态）；如需每格独立会话可加 `partition` 配置。
- 尚未做打包分发（electron-builder）与自动更新。
