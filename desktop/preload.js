// 预加载脚本：向 renderer 暴露最小化的壳能力（IPC 桥）。
// 保持 contextIsolation，只暴露必要接口。
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("jarvisShell", {
  // 接收主进程下发的配置（如 Jarvis 前端地址）
  onConfig: (cb) => {
    const handler = (_e, cfg) => cb(cfg);
    ipcRenderer.on("shell:config", handler);
    return () => ipcRenderer.removeListener("shell:config", handler);
  },
  // 接收 webview 内 target=_blank 打开请求（转为壳内新标签）
  onOpenUrl: (cb) => {
    const handler = (_e, url) => cb(url);
    ipcRenderer.on("shell:open-url", handler);
    return () => ipcRenderer.removeListener("shell:open-url", handler);
  },
});
