// rainyun 插件前端侧边栏视图。
// 约定：纯浏览器 ES module，用 window.Vue 渲染，导出 default 组件，不 import 'vue'。
// 功能：浏览雨云云服务器列表与详情，一键启动/关闭/重启，查看监控与机器密码。
// 数据：经 gateway 插件功能代理端点（/api/plugins/{node}/function-call）调用
//       plugin/api.py 白名单函数；API key 由 gateway 进程从环境变量
//       RAINYUN_API_KEY 读取，前端不接触 key。
const PLUGIN = "rainyun";

// 复刻 App.vue 的 gateway 地址解析（侧边栏组件无 props 注入，需自行解析）
function parseGatewayAddress(address) {
  address = (address || "").trim();
  if (!address) return null;
  if (address.includes("://")) {
    try {
      const url = new URL(address);
      return {
        protocol: url.protocol.replace(":", ""),
        host: url.hostname,
        port:
          url.port ||
          (url.protocol === "https:" || url.protocol === "wss:" ? "443" : "80"),
        path: url.pathname,
      };
    } catch {
      return null;
    }
  }
  if (address.includes(":")) {
    const parts = address.split(":");
    if (parts.length === 2) {
      return { protocol: null, host: parts[0], port: parts[1], path: "" };
    }
  }
  return { protocol: null, host: address, port: "8000", path: "" };
}

function getHttpProtocol() {
  return window.location.protocol === "https:" ? "https" : "http";
}

function gatewayBase() {
  const parsed = parseGatewayAddress(
    localStorage.getItem("jarvis_gateway_url") || "",
  );
  const host = (parsed && parsed.host) || "127.0.0.1";
  const port = (parsed && parsed.port) || "8000";
  const protocol =
    parsed && parsed.protocol === "https" ? "https" : getHttpProtocol();
  return `${protocol}://${host}:${port}`;
}

// 通过 gateway 插件功能代理端点调用插件私有功能
async function callFunction(functionName, args, nodeId) {
  const authedFetch =
    (typeof window !== "undefined" && window.__jarvisFetch) || fetch;
  const targetNodeId = String(nodeId || "master").trim() || "master";
  const resp = await authedFetch(
    `${gatewayBase()}/api/plugins/${encodeURIComponent(targetNodeId)}/function-call`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        plugin: PLUGIN,
        function: functionName,
        arguments: args || {},
      }),
    },
  );
  let result;
  try {
    result = await resp.json();
  } catch (e) {
    throw new Error("网关响应异常", { cause: e });
  }
  if (!result.success) {
    const err = result.error || {};
    throw new Error(err.message || err.code || "调用失败");
  }
  const payload = result.result || {};
  if (payload.success === false) {
    const err = payload.error || {};
    throw new Error(err.message || err.code || "操作失败");
  }
  return payload.data;
}

function fmtTime(ts) {
  if (!ts) return "-";
  try {
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return String(ts);
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(
      d.getHours(),
    )}:${p(d.getMinutes())}`;
  } catch {
    return String(ts);
  }
}

// 状态色：running 绿、stopped 红、其它（启动中/关闭中等）橙
function statusColor(status) {
  const s = String(status || "").toLowerCase();
  if (s.includes("run") || s.includes("on") || s === "running") return "#3fb950";
  if (s.includes("stop") || s.includes("off") || s.includes("shut"))
    return "#f85149";
  return "#d29922";
}

export default {
  name: "RainyunSidebarView",
  props: {
    nodes: { type: Array, default: () => [] },
  },
  data() {
    return {
      nodeId: "master",
      loading: false,
      busy: false,
      error: "",
      message: "",
      servers: [],
      total: 0,
      selected: null, // 当前查看详情的实例
      monitor: null, // 当前实例监控数据
      password: "", // 当前实例密码（点击后加载）
    };
  },
  computed: {
    nodeLabel() {
      return (n) => n.node_name || n.node_id || "节点";
    },
  },
  mounted() {
    if (this.nodes && this.nodes.length > 0) {
      this.nodeId = this.nodes[0].node_id || "master";
    }
    this.refresh();
  },
  methods: {
    fmtTime,
    statusColor,
    async refresh() {
      this.loading = true;
      this.error = "";
      this.message = "";
      try {
        const data = await callFunction(
          "list_servers",
          { page: 1, per_page: 100 },
          this.nodeId,
        );
        this.servers = (data && data.records) || [];
        this.total = (data && data.total) || this.servers.length;
      } catch (e) {
        this.error = e.message || String(e);
      } finally {
        this.loading = false;
      }
    },
    async openServer(s) {
      this.selected = s;
      this.monitor = null;
      this.password = "";
      this.error = "";
      this.message = "";
      try {
        const data = await callFunction(
          "get_server",
          { server_id: s.ID },
          this.nodeId,
        );
        if (data && data.ID) this.selected = data;
      } catch (e) {
        this.error = e.message || String(e);
      }
    },
    backToList() {
      this.selected = null;
      this.monitor = null;
      this.password = "";
      this.error = "";
      this.message = "";
    },
    async doAction(action) {
      if (!this.selected) return;
      const id = this.selected.ID;
      const label = { start: "启动", stop: "关闭", reboot: "重启" }[action];
      if (!window.confirm(`确认${label}实例 ${id}？`)) return;
      this.busy = true;
      this.error = "";
      this.message = "";
      try {
        await callFunction(`${action}_server`, { server_id: id }, this.nodeId);
        this.message = `已提交${label}操作`;
        // 稍等后刷新详情与列表
        setTimeout(() => {
          this.openServer({ ID: id });
          this.refresh();
        }, 1500);
      } catch (e) {
        this.error = e.message || String(e);
      } finally {
        this.busy = false;
      }
    },
    async loadMonitor() {
      if (!this.selected) return;
      this.error = "";
      try {
        const end = Math.floor(Date.now() / 1000);
        const start = end - 3600;
        this.monitor = await callFunction(
          "get_monitor",
          { server_id: this.selected.ID, start_date: start, end_date: end },
          this.nodeId,
        );
        if (!this.monitor || !(this.monitor.Columns || []).length) {
          this.message = "暂无监控数据";
        }
      } catch (e) {
        this.error = e.message || String(e);
      }
    },
    async loadPassword() {
      if (!this.selected) return;
      this.error = "";
      try {
        const data = await callFunction(
          "get_password",
          { server_id: this.selected.ID },
          this.nodeId,
        );
        this.password = (data && data.password) || "（未设置密码）";
      } catch (e) {
        this.error = e.message || String(e);
      }
    },
    monitorRows() {
      if (!this.monitor) return [];
      const cols = this.monitor.Columns || [];
      const values = this.monitor.Values || [];
      return values.map((row) => {
        const obj = {};
        cols.forEach((c, i) => {
          obj[c] = c === "time" ? fmtTime(row[i]) : row[i];
        });
        return obj;
      });
    },
  },
  template: `
  <div style="padding:12px;font-size:13px;color:#ddd;overflow:auto;height:100%;box-sizing:border-box;">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
      <strong style="font-size:14px;">雨云</strong>
      <button @click="refresh()" :disabled="loading"
        style="padding:4px 8px;background:#333;color:#ddd;border:none;border-radius:4px;cursor:pointer;">🔄</button>
    </div>
    <div v-if="nodes && nodes.length > 0" style="display:flex;align-items:center;gap:6px;margin-bottom:10px;">
      <span style="font-size:11px;color:#888;">节点</span>
      <select v-model="nodeId" @change="refresh()"
        style="flex:1;min-width:0;padding:4px 6px;background:#1e1e1e;color:#ddd;border:1px solid #444;border-radius:4px;font-size:12px;">
        <option v-for="n in nodes" :key="n.node_id" :value="n.node_id">{{ nodeLabel(n) }}</option>
      </select>
    </div>

    <div v-if="message" style="margin-bottom:8px;padding:6px;background:#1f6feb33;border-radius:4px;font-size:12px;">{{ message }}</div>
    <div v-if="error" style="margin-bottom:8px;padding:6px;background:#f8514933;border-radius:4px;font-size:12px;color:#f85149;">{{ error }}</div>

    <!-- 列表视图 -->
    <div v-if="!selected">
      <div v-if="loading" style="color:#888;padding:20px;text-align:center;">加载中…</div>
      <div v-else-if="servers.length === 0" style="color:#888;padding:20px;text-align:center;">暂无云服务器</div>
      <div v-for="s in servers" :key="s.ID" @click="openServer(s)"
        style="padding:8px;margin-bottom:6px;background:#252526;border-radius:6px;cursor:pointer;border-left:3px solid #58a6ff;">
        <div style="display:flex;justify-content:space-between;">
          <span style="color:#888;">#{{ s.ID }} {{ s.Tag || '' }}</span>
          <span :style="{color: statusColor(s.Status), fontSize:'11px'}">{{ s.Status }}</span>
        </div>
        <div style="margin-top:2px;font-weight:600;">{{ s.OsName || '未知系统' }}</div>
        <div style="font-size:11px;color:#888;margin-top:2px;">
          {{ s.CPU }}核 / {{ s.Memory }}MB / {{ s.Disk }}GB · {{ s.MainIPv4 || '无公网IP' }}
        </div>
        <div style="font-size:11px;color:#888;margin-top:2px;">到期 {{ fmtTime(s.ExpDate) }}</div>
      </div>
      <div v-if="servers.length > 0" style="text-align:center;font-size:11px;color:#888;margin-top:10px;">
        共 {{ total }} 台
      </div>
    </div>

    <!-- 详情视图 -->
    <div v-else>
      <button @click="backToList"
        style="margin-bottom:10px;padding:4px 10px;background:#333;color:#ddd;border:none;border-radius:4px;cursor:pointer;font-size:12px;">← 返回列表</button>
      <div style="padding:10px;background:#252526;border-radius:6px;margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;margin-bottom:6px;">
          <strong>#{{ selected.ID }} {{ selected.Tag || '' }}</strong>
          <span :style="{color: statusColor(selected.Status), fontSize:'12px'}">{{ selected.Status }}</span>
        </div>
        <div style="font-size:12px;line-height:1.8;">
          <div>系统：{{ selected.OsName || '-' }}</div>
          <div>配置：{{ selected.CPU }} 核 / {{ selected.Memory }} MB / {{ selected.Disk }} GB</div>
          <div>主IPv4：{{ selected.MainIPv4 || '-' }}</div>
          <div>内网IPv4：{{ selected.IntIPv4 || '-' }}</div>
          <div>创建：{{ fmtTime(selected.CreateDate) }}</div>
          <div>到期：{{ fmtTime(selected.ExpDate) }}</div>
          <div>自动续费：{{ selected.AutoRenew ? '是' : '否' }}</div>
        </div>
      </div>

      <div style="display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap;">
        <button @click="doAction('start')" :disabled="busy"
          style="padding:5px 12px;background:#238636;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:12px;">启动</button>
        <button @click="doAction('stop')" :disabled="busy"
          style="padding:5px 12px;background:#da3633;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:12px;">关闭</button>
        <button @click="doAction('reboot')" :disabled="busy"
          style="padding:5px 12px;background:#9e6a03;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:12px;">重启</button>
      </div>

      <div style="display:flex;gap:6px;margin-bottom:10px;">
        <button @click="loadMonitor"
          style="padding:5px 12px;background:#333;color:#ddd;border:none;border-radius:4px;cursor:pointer;font-size:12px;">查看监控（近1小时）</button>
        <button @click="loadPassword"
          style="padding:5px 12px;background:#333;color:#ddd;border:none;border-radius:4px;cursor:pointer;font-size:12px;">查看密码</button>
      </div>

      <div v-if="password" style="margin-bottom:10px;padding:8px;background:#252526;border-radius:6px;font-size:12px;">
        机器密码：<code style="color:#58a6ff;">{{ password }}</code>
      </div>

      <div v-if="monitor" style="padding:8px;background:#252526;border-radius:6px;font-size:11px;overflow:auto;">
        <div style="margin-bottom:6px;color:#888;">监控（{{ (monitor.Columns || []).join(' / ') }}）</div>
        <div v-for="(row, i) in monitorRows()" :key="i" style="white-space:nowrap;line-height:1.6;">
          {{ Object.values(row).join('  ') }}
        </div>
      </div>
    </div>
  </div>
  `,
};
