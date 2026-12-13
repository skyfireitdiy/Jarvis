// TerminalPanel 的组件单元测试（vitest + @vue/test-utils + jsdom）。
//
// 运行方式（在 frontend 目录下执行）：
//   npx vitest run src/components/TerminalPanel.test.js   # 只跑本文件
//   npm run test:vitest                                   # 跑全部 vitest 用例
//
// 说明：TerminalPanel 是纯展示型组件——由 props 驱动渲染、通过 emit 向外
// 通知交互。本测试重点覆盖「恢复会话」场景：只要 sessions 里有会话，
// 标签栏与内容区 hostEl 都应渲染并触发 setHostRef 事件，这是 App.vue 中
// setTerminalHostRef → initIndependentTerminal 初始化 xterm 的前置条件
// （修复「重新登录后只见标签不见 xterm」Bug 的回归保障）。
import { describe, test, expect } from "vitest";
import { mount } from "@vue/test-utils";
import TerminalPanel from "./TerminalPanel.vue";

// 构造一个会话
const session = (terminalId, overrides = {}) => ({
  terminal_id: terminalId,
  interpreter: "bash",
  access: "owner",
  ...overrides,
});

function mountPanel(props = {}) {
  return mount(TerminalPanel, {
    props: {
      visible: true,
      active: false,
      embedded: true,
      interaction: {},
      panelStyle: {},
      nodeOptions: [],
      selectedNodeId: "",
      socket: null,
      sessions: [],
      activeId: "",
      resizeDirections: [],
      formatNodeLabel: (n) => n.label || n.node_id,
      ...props,
    },
  });
}

describe("TerminalPanel 恢复会话渲染", () => {
  test("sessions 为空时显示空态，不触发 setHostRef", () => {
    const wrapper = mountPanel();
    expect(wrapper.find(".terminal-empty").exists()).toBe(true);
    expect(wrapper.emitted("setHostRef")).toBeUndefined();
  });

  test("sessions 有数据时渲染标签", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2")],
      activeId: "t1",
    });
    const tabs = wrapper.findAll(".terminal-tab");
    expect(tabs.length).toBe(2);
    expect(tabs[0].text()).toContain("bash");
  });

  test("sessions 有数据时内容区 hostEl 渲染并触发 setHostRef（el 非 null）", () => {
    const wrapper = mountPanel({
      sessions: [session("t1")],
      activeId: "t1",
    });
    // 内容区 host 容器渲染
    expect(wrapper.findAll(".terminal-host").length).toBe(1);
    // 触发 setHostRef，且 el 为真实 DOM 元素（非 null）
    const emitted = wrapper.emitted("setHostRef");
    expect(emitted).toBeTruthy();
    const [terminalId, el] = emitted[0];
    expect(terminalId).toBe("t1");
    expect(el).toBeTruthy();
    expect(el.nodeType).toBe(1); // ELEMENT_NODE
  });

  test("多个会话只渲染激活终端的 host（非激活终端不挂载 host，避免零尺寸轮询）", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2")],
      activeId: "t1",
    });
    const emitted = wrapper.emitted("setHostRef");
    expect(emitted).toBeTruthy();
    const ids = emitted.map((e) => e[0]);
    expect(ids).toContain("t1");
    expect(ids).not.toContain("t2");
    // 内容区 host 容器数量 = 1（仅激活终端）
    expect(wrapper.findAll(".terminal-host").length).toBe(1);
    // 切换激活终端后 host 随 key 重建，指向新终端
    wrapper.setProps({ activeId: "t2" });
    return wrapper.vm.$nextTick().then(() => {
      expect(wrapper.findAll(".terminal-host").length).toBe(1);
      const latest = wrapper.emitted("setHostRef").map((e) => e[0]);
      expect(latest).toContain("t2");
    });
  });
  test("activeId 未命中任何会话时回退渲染第一个会话的 host（非嵌入单面板）", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2")],
      activeId: "gone",
      embedded: false,
    });
    expect(wrapper.findAll(".terminal-host").length).toBe(1);
    const ids = wrapper.emitted("setHostRef").map((e) => e[0]);
    expect(ids).toContain("t1");
  });
  test("嵌入 pane 时 activeId 未命中不回退渲染其它终端（避免多 pane 抢同一 hostEl 卡死）", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2")],
      activeId: "gone",
      embedded: true,
    });
    // 不渲染任何 host，只显示等待/断开提示
    expect(wrapper.findAll(".terminal-host").length).toBe(0);
    expect(wrapper.find(".terminal-empty").exists()).toBe(true);
    expect(wrapper.emitted("setHostRef")).toBeUndefined();
  });

  test("owner 会话显示分享与关闭按钮，read 会话显示只读徽标", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2", { access: "read" })],
      activeId: "t1",
    });
    expect(wrapper.find(".terminal-tab-share").exists()).toBe(true);
    expect(wrapper.find(".terminal-tab-close").exists()).toBe(true);
    const readTab = wrapper.findAll(".terminal-tab")[1];
    expect(readTab.classes()).toContain("terminal-tab-readonly");
    expect(readTab.find(".terminal-tab-badge").exists()).toBe(true);
  });

  test("同步按钮存在，点击触发 syncTerminals 事件（恢复所有有权限终端）", () => {
    const wrapper = mountPanel({ socket: {} });
    // 同步按钮在终端面板操作区
    const syncBtn = wrapper
      .findAll(".terminal-create-btn")
      .find((b) => b.text() === "🔄");
    expect(syncBtn).toBeTruthy();
    syncBtn.trigger("click");
    const emitted = wrapper.emitted("syncTerminals");
    expect(emitted).toBeTruthy();
    expect(emitted.length).toBe(1);
  });
});

describe("TerminalPanel 分屏模式（pinnedTerminalId）", () => {
  test("pinnedTerminalId 命中时只渲染该终端的 host，且不显示标签栏", () => {
    const wrapper = mountPanel({ 
      sessions: [session("t1"), session("t2")],
      activeId: "t1",
      pinnedTerminalId: "t2", pinned: true });
    // 分屏模式不显示标签栏
    expect(wrapper.findAll(".terminal-tab").length).toBe(0);
    // 只渲染一个 host，且绑定的是 pinned 的 t2（而非 activeId 的 t1）
    expect(wrapper.findAll(".terminal-host").length).toBe(1);
    const ids = wrapper.emitted("setHostRef").map((e) => e[0]);
    expect(ids).toContain("t2");
    expect(ids).not.toContain("t1");
  });

  test("pinnedTerminalId 未命中会话时显示断开提示，不渲染 host", () => {
    const wrapper = mountPanel({ 
      sessions: [session("t1")],
      activeId: "t1",
      pinnedTerminalId: "gone", pinned: true });
    expect(wrapper.findAll(".terminal-host").length).toBe(0);
    expect(wrapper.find(".terminal-empty").text()).toContain("终端已断开");
    // 不会回退渲染 activeId 的终端（避免分屏 pane 显示错误终端）
    const emitted = wrapper.emitted("setHostRef");
    expect(emitted).toBeUndefined();
  });

  test("pinned 但 pinnedTerminalId 为空时显示创建中提示，绝不回退渲染 activeSession（卡死根因回归）", () => {
    // 分屏 pane 刚分割、terminal_created 尚未回包时 terminalId 为 null。
    // 若此时回退到标签页模式渲染全局 activeSession，多个未绑定 pane 会争抢同一 hostEl，
    // 触发 "Maximum recursive updates exceeded" 卡死页面。
    const wrapper = mountPanel({
      sessions: [session("t1")],
      activeId: "t1",
      pinnedTerminalId: null,
      pinned: true,
    });
    expect(wrapper.findAll(".terminal-tab").length).toBe(0);
    expect(wrapper.findAll(".terminal-host").length).toBe(0);
    expect(wrapper.emitted("setHostRef")).toBeUndefined();
    expect(wrapper.find(".terminal-empty").text()).toContain("正在创建终端");
  });
  test("无 pinnedTerminalId 时保持标签页行为（单面板零回归）", () => {
    const wrapper = mountPanel({
      sessions: [session("t1"), session("t2")],
      activeId: "t1",
    });
    // 标签栏正常渲染
    expect(wrapper.findAll(".terminal-tab").length).toBe(2);
    // 只渲染激活终端 t1 的 host
    expect(wrapper.findAll(".terminal-host").length).toBe(1);
    const ids = wrapper.emitted("setHostRef").map((e) => e[0]);
    expect(ids).toContain("t1");
    expect(ids).not.toContain("t2");
  });

  test("多个分屏 pane 各绑定不同终端时互不影响", () => {
    const sessions = [session("t1"), session("t2")];
    const w1 = mountPanel({  sessions, activeId: "t1", pinnedTerminalId: "t1", pinned: true });
    const w2 = mountPanel({  sessions, activeId: "t1", pinnedTerminalId: "t2", pinned: true });
    expect(w1.emitted("setHostRef").map((e) => e[0])).toContain("t1");
    expect(w2.emitted("setHostRef").map((e) => e[0])).toContain("t2");
    // 两个 pane 的 host 元素是不同 DOM 节点
    const el1 = w1.emitted("setHostRef")[0][1];
    const el2 = w2.emitted("setHostRef")[0][1];
    expect(el1).not.toBe(el2);
  });

  test("分屏模式隐藏「关闭面板」按钮（关闭语义交给 pane 头部）", () => {
    const pinned = mountPanel({  sessions: [session("t1")], activeId: "t1", pinnedTerminalId: "t1", pinned: true });
    const titles = pinned.findAll(".terminal-create-btn").map((b) => b.attributes("title"));
    expect(titles).not.toContain("关闭面板");
    // 单面板模式仍保留「关闭面板」
    const single = mountPanel({ sessions: [session("t1")], activeId: "t1" });
    const singleTitles = single.findAll(".terminal-create-btn").map((b) => b.attributes("title"));
    expect(singleTitles).toContain("关闭面板");
  });

  test("pinnedMissing 暴露：绑定终端存在为 false，不存在为 true", () => {
    const ok = mountPanel({  sessions: [session("t1")], activeId: "t1", pinnedTerminalId: "t1", pinned: true });
    expect(ok.vm.pinnedMissing).toBe(false);
    const gone = mountPanel({  sessions: [session("t1")], activeId: "t1", pinnedTerminalId: "gone", pinned: true });
    expect(gone.vm.pinnedMissing).toBe(true);
    // 单面板模式（无 pinned）不算「缺失」，避免误触发自动补建
    const single = mountPanel({ sessions: [session("t1")], activeId: "t1" });
    expect(single.vm.pinnedMissing).toBe(false);
  });
});

describe("TerminalPanel 标签标题与右键菜单", () => {
  test("会话有自定义 title 时优先显示 title，否则回退 interpreter", () => {
    const wrapper = mountPanel({
      sessions: [
        session("t1", { title: "构建日志" }),
        session("t2"),
      ],
      activeId: "t1",
    });
    const tabs = wrapper.findAll(".terminal-tab");
    expect(tabs[0].text()).toContain("构建日志");
    expect(tabs[0].text()).not.toContain("bash");
    expect(tabs[1].text()).toContain("bash");
  });

  test("在标签上右键触发 tabContextMenu 事件，携带 terminal_id 与事件对象", async () => {
    const wrapper = mountPanel({ sessions: [session("t1"), session("t2")], activeId: "t1" });
    const tabs = wrapper.findAll(".terminal-tab");
    await tabs[1].trigger("contextmenu");
    const events = wrapper.emitted("tabContextMenu");
    expect(events).toBeTruthy();
    expect(events.length).toBe(1);
    expect(events[0][0]).toBe("t2");
    expect(events[0][1]).toBeTruthy();
  });
});
