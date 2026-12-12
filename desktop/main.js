// Jarvis 桌面壳主进程。
// 架构：一个 BrowserWindow 承载 renderer（本地 index.html），renderer 里用 <webview>
// 标签实现分屏浏览器与固定 Jarvis 面板。主进程只负责窗口生命周期与安全策略。
const { app, BrowserWindow, shell } = require("electron");
const path = require("path");

// Jarvis 前端地址：优先环境变量，其次命令行 --jarvis-url=，默认本机 preview 端口。
function resolveJarvisUrl() {
  const fromEnv = process.env.JARVIS_FRONTEND_URL;
  if (fromEnv) return fromEnv;
  const arg = process.argv.find((a) => a.startsWith("--jarvis-url="));
  if (arg) return arg.slice("--jarvis-url=".length);
  const host = process.env.JARVIS_FRONTEND_HOST || "127.0.0.1";
  const port = process.env.JARVIS_FRONTEND_PORT || "5173";
  return `http://${host}:${port}`;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: "#1e1e1e",
    title: "Jarvis Desktop",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false, // preload 需要 require electron；renderer 无 node 能力
      webviewTag: true,
    },
  });

  // 允许 webview 内的 target=_blank 由 renderer 处理为壳内新标签，而不是弹系统窗口。
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) {
      win.webContents.send("shell:open-url", url);
    }
    return { action: "deny" };
  });

  win.loadFile(path.join(__dirname, "index.html"));
  return win;
}

app.whenReady().then(() => {
  const win = createWindow();
  win.webContents.once("did-finish-load", () => {
    win.webContents.send("shell:config", { jarvisUrl: resolveJarvisUrl() });
  });

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

// 外部协议（mailto 等）交给系统处理
app.on("web-contents-created", (_e, contents) => {
  contents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) return { action: "allow" };
    if (/^(mailto|tel):/.test(url)) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });
});
