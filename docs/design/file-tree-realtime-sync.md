# 前端工作区目录树实时同步（事件驱动，非轮询）

## 1. 背景与问题

前端「工作区 → 文件」目录树此前只能在**手动操作后**刷新（新建/删除/重命名/上传等
操作自身触发一次刷新）。若文件变化来自 Agent、终端、外部编辑器或 `git` 命令，
目录树不会更新，用户必须手动点刷新。

**约束**：不允许前端轮询（`setInterval` 拉 `/directories`），不允许递归监听整棵
目录树（大仓库下 inotify 句柄与 CPU 开销不可接受）。

## 2. 方案：按需单层监听 + WebSocket 推送

```
前端展开目录 ──POST /api/node/{node_id}/file-tree/watch──▶ 后端 watchdog(inotify)
                                                              │ 只监听该目录，非递归
前端折叠目录 ──POST .../file-tree/unwatch──────────────────▶ 注销监听（释放句柄）
                                                              │
文件变化 ──▶ 300ms 防抖 ──▶ 事件列表 ──▶ WebSocket {"type":"file_tree_change"} ──▶ 前端
                                                              │
前端只刷新「变化的那一个目录节点」（200ms 防抖合并）
```

关键设计点：

| 关注点 | 做法 | 原因 |
| --- | --- | --- |
| 监听范围 | 只监听**前端当前展开**的目录，单层非递归 | 空闲时零监听、零请求；展开 N 个目录只占 N 个 inotify 句柄 |
| 触发方式 | 前端主动注册/注销 | 后端不猜测用户在看什么目录 |
| 引用计数 | `watch()` / `unwatch()` 对同一 `(agent_id, dir_path)` 计数，归零才真正 unschedule | 同一目录可能被多个视图/重渲染重复注册 |
| 防抖 | 后端 300ms（按 `(事件类型, 文件名)` 去重）、前端 200ms | 一次保存操作常产生 create+modify+close_write 多条事件 |
| 忽略目录 | `.git` / `node_modules` / `__pycache__` / `.venv` / `dist` / `build` / `.mypy_cache` / `.pytest_cache` | 这些目录变化量大且用户不关心 |
| 降级 | 监听失败（目录不存在、inotify 耗尽、节点离线）返回 `success=true, watching=false`，不抛异常 | 前端静默退化为原有手动刷新，不打断用户操作 |
| 跨节点 | 前端只传 `agent_id` + `dir_path`，后端按 Agent 归属节点路由 | 用户明确要求"一步到位支持子节点"，Agent 大量跑在 worker 上 |

## 3. 后端实现

### 3.1 监听管理器

`src/jarvis/jarvis_web_gateway/file_tree_watcher.py`

- `FileTreeWatchManager`：封装单个 watchdog `Observer`（进程级单例），
  `watch(agent_id, dir_path) -> bool` / `unwatch(agent_id, dir_path)` /
  `unwatch_all(agent_id)` / `is_watching()` / `get_refcount()` / `active_count()` / `shutdown()`
- 进程级单例：`init_file_tree_watch_manager(on_change=...)` /
  `get_file_tree_watch_manager()` / `shutdown_file_tree_watch_manager()`
- 忽略规则只判断**事件路径的直接父目录名**；若监听根自身就是噪声目录名则放行；
  handler 内二次校验 `os.path.dirname(path) == watch_root`，避免递归事件漏网

### 3.2 HTTP 接口

`src/jarvis/jarvis_web_gateway/app.py`

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/file-tree/watch` | `file:read` | 直接注册（内部/兼容路径） |
| POST | `/api/file-tree/unwatch` | `file:read` | 直接注销 |
| POST | `/api/node/{node_id}/file-tree/watch` | `file:read` | **前端实际使用**的节点代理路径 |
| POST | `/api/node/{node_id}/file-tree/unwatch` | `file:read` | 同上 |

请求体：`{"agent_id": str, "dir_path": str, "node_id": str(可选)}`
响应：`{"success": true, "data": {"watching": bool}}`

> ⚠️ **易踩坑**：前端统一走 `/api/node/{node_id}/...` 节点代理路径，
> 该路径由 `_dispatch_node_http_request()` 分发，**必须**在其中登记
> `/file-tree/watch|unwatch`，否则会返回 `unsupported node api path`（HTTP 404），
> 表现为"展开目录后永远收不到实时刷新"。

### 3.3 跨节点路由

`_handle_file_tree_watch_request()` 的节点判定顺序：

1. 请求显式带 `node_id` → 以显式值为准；
2. 否则按 `agent_route_registry.get(agent_id).node_id` 取 Agent 归属节点；
3. 都取不到 → 回退本地节点（master）。

- **本节点**：直接调用本地 `FileTreeWatchManager`；
- **远端节点**：`send_request_to_node(node_id, NODE_FILE_TREE_WATCH_REQUEST, ...)`，
  子节点 `ChildNodeClient` 侧处理后再把变化用 `NODE_FILE_TREE_CHANGE` 回传 master。

### 3.4 广播

`_publish_file_tree_change(agent_id, dir_path, events)` 在 watchdog/定时器线程中被调用，
必须 `loop.call_soon_threadsafe(router.publish, message, None)` 切回事件循环再广播：

```json
{
  "type": "file_tree_change",
  "payload": {
    "agent_id": "fe82721e-...",
    "dir_path": "/home/user/proj/src",
    "events": [{"type": "created", "name": "a.txt"}]
  }
}
```

## 4. 前端实现

`src/jarvis/jarvis_service/frontend/src/composables/useFileTree.js`

| 函数 | 作用 |
| --- | --- |
| `watchFileTreeDir(agentId, dirPath)` | 幂等注册；`unsupported` 状态不再重试 |
| `unwatchFileTreeDir(agentId, dirPath)` | 幂等注销（未成功注册过的目录不发请求） |
| `unwatchAllFileTreeDirs(agentId)` | Agent 收起 / 文件树重置时批量注销 |
| `refreshFileTreeDirByPush(agentId, dirPath)` | 收到推送后刷新对应目录节点（展开态校验 + 200ms 防抖） |

挂接点：

- `toggleNodeExpand()`：展开 → `watchFileTreeDir`（不 await，避免拖慢交互）；折叠 → `unwatchFileTreeDir`
- `toggleAgentExpanded()`：收起 Agent → `unwatchAllFileTreeDirs`
- `resetFileTreeState()`：重置前先 `unwatchAllFileTreeDirs`

`src/jarvis/jarvis_service/frontend/src/composables/useMessage.js` 新增
`onFileTreeChange` 回调注入，`handleMessage` 中分发 `file_tree_change`
（回调异常只 `console.warn`，不打断 WebSocket 消息分发）。

`src/jarvis/jarvis_service/frontend/src/App.vue` 把两者接起来：

```js
useMessage({
  // ...
  onFileTreeChange: (payload) => {
    if (!payload?.agent_id || !payload?.dir_path) return
    refreshFileTreeDirByPush(payload.agent_id, payload.dir_path)
  },
})
```

## 5. 验证

### 5.1 单元测试

```bash
# 后端
python3 -m pytest tests/jarvis_web_gateway/ \
  --ignore=tests/jarvis_web_gateway/test_browser_ext_capabilities_e2e.py
# → 419 passed

# 前端
cd src/jarvis/jarvis_service/frontend && npm run test:vitest
# → 1333 passed
```

覆盖要点：

- `test_file_tree_watcher.py`（17）：引用计数、防抖、忽略规则、OSError 降级、shutdown
- `test_file_tree_watch_api.py`（17）：接口鉴权、参数校验、注册/注销、广播消息结构，
  **child 节点必须用 `NodeConnectionManager` 的监听管理器、master 节点必须用进程级单例**，
  **订阅表登记（含节点代理路径补记）与降级**
- `test_node_file_tree_watch.py`（26）：子节点侧 watch/unwatch、变化回传、master 广播、断线清理，
  **断线重连后按订阅表重放 watch（含无订阅跳过、单条失败不中断）**
- `test_file_tree_watch_node_route.py`（9）：**节点代理路径分发** + **按 Agent 归属节点路由**
  （file-tree 相关 4 个文件合计 73 passed）
- `useFileTree.test.js`：展开注册 / 折叠注销 / 重复展开不重复注册 / 不支持时静默降级 /
  推送只刷新对应目录 / 已折叠不刷新 / 连续推送合并 / **请求打到 Agent 归属节点
  （URL 形如 `/api/node/<node_id>/file-tree/watch`，body 带 `node_id`）**
- `useMessage.test.js`：`file_tree_change` payload 透传 / 未注入不抛异常 / 回调异常不打断分发

### 5.2 端到端实测（master 本机）

```bash
TOKEN=$JARVIS_AUTH_TOKEN
# 1. 注册监听
curl -s -X POST "http://127.0.0.1:8000/api/node/master/file-tree/watch" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"agent_id":"<agent-id>","dir_path":"/tmp/ft_e2e"}'
# → {"success": true, "data": {"watching": true}}

# 2. 同时挂一个 WebSocket 客户端，然后触发文件变化
touch /tmp/ft_e2e/hello.txt
# → 收到 {"type":"file_tree_change","payload":{"agent_id":"...","dir_path":"/tmp/ft_e2e",
#           "events":[{"type":"created","name":"hello.txt"},{"type":"modified","name":"hello.txt"}]}}

# 3. 注销
curl -s -X POST "http://127.0.0.1:8000/api/node/master/file-tree/unwatch" ...
# → {"success": true, "data": {"watching": false}}
```

WebSocket 客户端认证：`Sec-WebSocket-Protocol: jarvis-ws, jarvis-token.<urlencoded token>`。

### 5.3 空闲零轮询

打开工作区文件树后静置，浏览器 Network 面板不应出现周期性 `/directories` 请求；
只有展开/折叠时各出现一次 `file-tree/watch` / `file-tree/unwatch`。

## 6. 跨节点实测与坑位记录
### 6.1 实测结论（master 本机，已通过）
| 步骤 | 结果 |
| --- | --- |
| `POST /api/node/master/file-tree/watch` | 200，`{"success":true,"data":{"watching":true}}` |
| WebSocket 连 `ws://127.0.0.1:8000/api/node/master/ws` 后 `touch` 文件 | 收到 `file_tree_change`，`events` 含 `created` + `modified` |
| `POST .../file-tree/unwatch` | 200，`{"success":true,"data":{"watching":false}}` |

### 6.2 踩坑 1：节点代理路径未登记 dispatcher 分支（真实缺陷）
前端 `buildNodeHttpUrl(host, port, 'file-tree', action)` 生成的是
`/api/node/{node_id}/file-tree/watch`，而 `_dispatch_node_http_request()` 原先只处理
`/directories`、`/file-read`、`/file-write`、`/file-rename` 等，**没有** `/file-tree/*`，
于是请求落到 `unsupported node api path` 返回 404。前端把注册失败当"不支持"静默降级，
用户侧表现为"目录树永远不自动刷新"，且**没有任何报错**——这类静默降级缺陷必须靠
端到端实测（而不是单元测试）才能暴露。
> 教训：凡是新增"前端经节点代理访问"的接口，必须同时在 `_dispatch_node_http_request()`
> 中登记分支，并补一条走 `/api/node/{node_id}/...` 路径的用例。

### 6.3 踩坑 2：默认路由到本地节点
前端请求体只带 `agent_id` + `dir_path`，不带 `node_id`。若实现里默认
`target_node_id = local_node_id`，会把 worker 上 Agent 的目录当成本地路径去监听，
在 master 上监听一个不存在的目录 → `watching=false` 静默失败。
修复：`_resolve_agent_node_id(runtime, agent_id)` 读
`runtime.agent_route_registry.get(agent_id).node_id`，按 Agent 归属节点路由；
显式传 `node_id` 时以显式值为准。

### 6.4 坑位 3：`agent_route_registry` 可能为空
master 重启后路由表需等子节点连上并完成 `AGENT_LIST_REQUEST` 重建才填充。
若此时为空，按 Agent 路由会回退到本地节点。

**前端已改为显式传 `node_id`（已修复）**：此前 `useFileTree.js` 调用
`buildNodeHttpUrl(host, port, 'file-tree', action)`，而该函数签名是
`buildNodeHttpUrl(host, port, nodeId, path)`——第三个参数是 **nodeId**，于是
URL 变成 `/api/node/file-tree/watch`（nodeId 被写成字面量 `file-tree`、path 为空），
后端解析出的目标节点是 `file-tree` 而非真实节点，实际永远命中本地分支。
修复后取 Agent 归属节点：

```js
const targetNodeId = String(agent.node_id || '').trim() || 'master'
buildNodeHttpUrl(host, port, targetNodeId, `file-tree/${action}`)
// body 同时带上 node_id，后端以显式值为准
JSON.stringify({ agent_id, dir_path, node_id: targetNodeId })
```

后端路由优先级：**显式 `node_id` > `agent_route_registry` 查到的归属节点 > 本地节点**。
因此前端显式传参后不再依赖 `agent_route_registry` 是否已填充，冷启动窗口也不受影响。

> 教训：`buildNodeHttpUrl(host, port, nodeId, path)` 的参数顺序容易误用——把路径写在
> 第三位会把路径当成节点名。新增调用点时应断言生成 URL 形如
> `/api/node/<node_id>/<path>`（已在 `useFileTree.test.js` 加断言）。

### 6.5 跨节点实测（worker-83，已通过）

前置：worker-83 已升级到含本特性的版本（7.7.2）并重启，master 侧 `list_nodes`
可见 `worker-83 online`。

| 步骤 | 结果 |
| --- | --- |
| `POST /api/node/worker-83/file-tree/watch`（`dir_path=/tmp/ft_remote`） | 200，`{"success":true,"data":{"watching":true}}` |
| 经 `POST /api/node/worker-83/file-write` 在 worker 上创建文件 | master 侧 WebSocket 收到 `file_tree_change`，`events` 含 `created` + `modified` |
| 再次写入同一文件 | 收到 `file_tree_change`，`events` 含 `modified` |
| 经 `POST /api/node/worker-83/file-delete` 删除文件 | 收到 `file_tree_change`，`events` 含 `deleted` |
| `POST /api/node/worker-83/file-tree/unwatch` 后写文件 | **不再**收到推送（无泄漏） |

实测脚本要点：WebSocket 用
`ws://<master>/api/node/master/ws`，subprotocols 为
`["jarvis-ws", "jarvis-token." + urlencode(token)]`；连上后先收到 `{"type":"ready"}`，
随后才是业务消息。

### 6.6 踩坑 4：child 节点误用进程级监听管理器（跨节点收不到推送的真因）

这是跨节点实测失败**最隐蔽**的一个坑，值得单独记录。

**现象**：master 侧 `POST /api/node/worker-83/file-tree/watch` 返回
`{"success":true,"data":{"watching":true}}`，worker 上确实写入了文件，
watchdog 也确实产生了 inotify 事件，但 master 侧 WebSocket **一条
`file_tree_change` 都收不到**。

**排查过程**（关键：不能只看"返回 true"就认为成功）：

1. 在 worker 上单独跑脚本直接 new 一个 `FileTreeWatchManager` → 能收到事件，
   说明 watchdog 与文件系统监听本身没问题。
2. 在 worker 上单独跑脚本构造 `NodeConnectionManager` + `FakeWS`，调用
   `_get_file_tree_watch_manager()` 并 watch → `FakeWS.sent` 里确实有
   `node_file_tree_change`，说明 child 侧"监听 + 回传 master"链路代码也没问题。
3. 给 worker 进程挂上文件日志（`sitecustomize` 注入 FileHandler，因为 child 的
   stdout 是 socket，看不到日志），复现后看日志：worker **收到了**
   `node_http_proxy_request`（`path='file-tree/watch'`，`normalized='/file-tree/watch'`
   完全正确），但**没有任何 `[FILE_TREE_WATCH]` 日志**，且响应在 1~2ms 内返回。
4. 结论：`_dispatch_node_http_request()` 命中了 `/file-tree/watch` 分支，但
   `_handle_file_tree_watch_request()` 里取到的管理器**不是** conn_mgr 那个。

**根因**：进程里存在**两个**监听管理器实例：

- `init_file_tree_watch_manager(on_change=_publish_file_tree_change)` 在 `lifespan`
  启动时创建的**进程级单例**，回调只把变化广播给**本节点自己的前端**；
- `NodeConnectionManager._get_file_tree_watch_manager()` 惰性创建的**另一个实例**，
  回调是 `_schedule_file_tree_change_push`，会把变化经 `NODE_FILE_TREE_CHANGE`
  **回传 master**。

原实现里本节点分支统一调 `get_file_tree_watch_manager()`（单例）。这在 master 上
正确，但在 **child 上就是错的**：child 用单例监听，事件被广播给 child 自己的前端
（而 child 上没有前端连着），master 永远收不到。同时因为 `manager.watch()` 本身
成功返回 True，接口层返回 `watching:true`，形成"看起来成功、实际不通"的假象。

**修复**（`app.py::_handle_file_tree_watch_request`）：本节点分支先判断
`runtime.config.is_child`，child 节点优先取
`conn_mgr._get_file_tree_watch_manager()`（带回传回调），取不到才降级到单例；
master 节点保持走单例（master 的 conn_mgr 管理器回调语义是"回传 master"，
在本机用它等于绕一圈且语义错误）。

**回归测试**（`tests/jarvis_web_gateway/test_file_tree_watch_api.py`）：

- `test_child_node_uses_connection_manager_watcher`
- `test_child_node_unwatch_uses_connection_manager_watcher`
- `test_master_node_does_not_use_connection_manager_watcher`

> 教训：同一个能力存在多个实例（单例 vs. 带副作用的实例）时，"取哪个实例"必须
> 按节点角色显式分支，不能靠"默认取单例"。而且**接口返回 true 不等于链路通**，
> 跨节点特性必须端到端验证"变化是否真的到达对端"。

### 6.7 断线重连自动重放 watch

**要解决的问题**：child 断线时其进程内监听会被清理（避免 inotify 句柄泄漏），
重连后若不恢复，前端必须重新展开目录才能继续实时刷新——对用户表现为"目录树
莫名其妙不刷新了"。

**实现**：master 侧维护订阅表 `NodeConnectionManager._file_tree_watch_subscriptions`，
结构为 `{node_id: {(agent_id, dir_path)}}`。child 每次上线（含重连）时，
`handle_node_websocket` 在读循环启动后 `asyncio.create_task(_replay_file_tree_watches(node_id))`，
逐条重发 `NODE_FILE_TREE_WATCH_REQUEST`。

设计要点：

- **必须在读循环启动之后发**：响应只能由读循环从 WebSocket 读出并投递到
  `_pending_requests`，同步 await 会必然空等 timeout（与 §6.4 的
  `AGENT_LIST_REQUEST` 同一坑）。
- **单条失败不中断**：某个目录已被删除、或节点刚连上还不稳定时，只记日志并继续
  重放其余目录，末尾汇总一条
  `[FILE_TREE_WATCH] replayed watches on connect node_id=... replayed=N total=M`。
- **降级**：重放任何异常都不影响节点连接本身，前端仍可手动刷新。
- **订阅表在 master 侧登记**：见下方踩坑。

#### 踩坑 5：订阅登记点选错，重放永远无事可做

最初把 `_record_file_tree_subscription()` 放在 `_handle_file_tree_watch_request()`
的**远程分支**（`not is_local`）里，单测全绿，但端到端**必然失败**。

根因：前端请求 `/api/node/{node_id}/file-tree/watch` 先被**节点 HTTP 代理**
（`app.py::node_http_proxy`）接住，转发到目标 child，child 用同一 dispatcher 处理时
`target_node_id == local_node_id`，走的是**本地分支**——master 的远程分支根本不会执行，
订阅表恒为空，重放时 `pending` 为空直接 return。

修复：在代理层转发成功后补记订阅
（`_record_file_tree_subscription_from_proxy()`，解析请求体拿 `agent_id`/`dir_path`，
解析响应体确认 `success`）。之所以必须记在 master，是因为**重放的执行者是 master**，
child 自己记的表 master 读不到。

#### 端到端验证（worker-83，已通过）

两阶段脚本：先 watch 并确认基线推送，再**从外部真的杀掉 worker 进程**，等它掉线→
重新上线后写入文件，看是否**未重新 watch** 就收到推送。

| 步骤 | 结果 |
| --- | --- |
| watch `/tmp/ft_replay`，写 `before3.txt` | 收到推送（基线正常） |
| 在 worker-83 上 `kill -9` 全部 `jarvis-service run` 进程 | 节点掉线（`4) worker 掉线: True`） |
| 守护脚本自动拉起，节点重新上线 | `5) worker 重新上线: True`，PID 由 3430543 变为 3518566 |
| **不重新 watch**，直接写 `after3.txt` | 收到 `file_tree_change`，`events` 含 `modified` |

```
7) 重连后推送: {"agent_id":"probe","dir_path":"/tmp/ft_replay",
                "events":[{"type":"modified","name":"after3.txt"}]}
RESULT OK: 断线重连后监听自动恢复（未重新 watch）
```

> 教训：**"重连后仍收到推送"必须证明进程真的重启过**（比对 PID / 启动时间）。
> 第一版脚本用 `os.system("pkill -f ...")` 杀进程，但那条命令在 master 上执行、
> 杀不到 worker，worker 从头到尾没重启，监听一直存活——结论是假阳性。
> 而且当时 master 进程加载的还是**旧代码**（不含重放逻辑），失败才是真实现象。
> 跨节点 e2e 一定要同时确认三件事：**对端真的断了、对端真的重启了、本端跑的是新代码**。

## 7. 已知限制

1. **监听为单层非递归**：展开 `a` 后 `a/b/c` 内变化不会触发 `a` 的刷新，
   因为 `a/b` 未展开、未注册监听。这与"用户当前可见内容"语义一致。
2. **跨节点依赖子节点版本**：worker 节点必须运行包含 `file_tree_watcher.py` 的
   代码版本，否则 `/file-tree/watch` 会返回 `unsupported node api path`（404），
   前端退化为手动刷新（不报错）。实测环境 `worker-83` 已升级到 7.7.2 并验证通过；
   `worker-94` 仍为 7.7.0，需 `git pull` + 重启后才会生效。
3. **同一目录多次 watch 需配对 unwatch**：监听管理器按 `(agent_id, dir_path)` 做
   引用计数。同一前端连接重复展开/折叠会成对增减，正常使用不会泄漏；但若前端
   异常退出而未注销，计数会残留，需等节点断线重连清理。实测中"unwatch 后仍收到
   推送"均可用此语义解释（多次 watch 只 unwatch 一次），清空计数后即停止推送。
4. **`agent_route_registry` 冷启动为空**：master 重启后短时间内按 Agent 路由会回退本地。
   前端现已显式传 `node_id`（见 §6.4），因此该窗口对目录树实时刷新不再有影响；
   但其他仅传 `agent_id` 的调用点仍可能受影响。
