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
# → 403 passed

# 前端
cd src/jarvis/jarvis_service/frontend && npm run test:vitest
# → 1333 passed
```

覆盖要点：

- `test_file_tree_watcher.py`（17）：引用计数、防抖、忽略规则、OSError 降级、shutdown
- `test_file_tree_watch_api.py`（10）：接口鉴权、参数校验、注册/注销、广播消息结构
- `test_node_file_tree_watch.py`（21）：子节点侧 watch/unwatch、变化回传、master 广播、断线清理
- `test_file_tree_watch_node_route.py`（9）：**节点代理路径分发** + **按 Agent 归属节点路由**
- `useFileTree.test.js`：展开注册 / 折叠注销 / 重复展开不重复注册 / 不支持时静默降级 /
  推送只刷新对应目录 / 已折叠不刷新 / 连续推送合并 / 无 `node_id` 不发请求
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
**当前前端不受影响**（前端 URL 第二段是字面量 `file-tree`，解析出的 `node_id` 即本节点，
永远命中本地分支），但这也意味着**跨节点实时刷新目前需要前端传真实 `node_id` 才生效**，
属于后续待补项（见 §7）。

## 7. 已知限制

1. **子节点断线重连后不会自动恢复监听**：master 侧监听状态是内存态，worker 重连后
   需要前端重新展开目录（或后续补一次重注册机制）才会重新监听。
2. **监听为单层非递归**：展开 `a` 后 `a/b/c` 内变化不会触发 `a` 的刷新，
   因为 `a/b` 未展开、未注册监听。这与"用户当前可见内容"语义一致。
3. **跨节点依赖子节点版本**：worker 节点必须运行包含 `file_tree_watcher.py` 的
   代码版本，否则 `NODE_FILE_TREE_WATCH_REQUEST` 会返回 `INTERNAL_ERROR`，
   前端退化为手动刷新（不报错）。实测环境 `worker-83` 仍为 7.7.0（无该文件），
   `POST /api/node/worker-83/file-tree/watch` 返回 404 `unsupported node api path`，
   需 `git pull` + 重启 `jarvis-child.service` 后重测。
4. **前端尚未传真实 `node_id`**：见 §6.4，跨节点实时刷新需前端把 `node_id` 传成
   Agent 归属节点（或依赖 `agent_route_registry` 可用）才真正生效。
5. **`agent_route_registry` 冷启动为空**：master 重启后短时间内按 Agent 路由会回退本地。
