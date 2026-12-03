// image-preview 插件前端（context_menu_items 扩展点）。
// 本扩展点不需要加载 Vue 组件：菜单条目与回调由 useFileTree.js 直接处理
// （点击后经 /function-call 调用 plugin/api.py 的 preview_image，返回
// data.kind === "image" 时宿主打开图片预览弹窗）。
// 此文件仅作为 entry 占位，满足 fetchPluginExtensions 对 entry 字段的校验。
export default {};
