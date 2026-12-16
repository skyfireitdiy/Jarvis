// CreateAgentModal 的组件单元测试（vitest + @vue/test-utils + jsdom）。
//
// 运行方式（在 frontend 目录下执行）：
//   npx vitest run src/components/CreateAgentModal.test.js   # 只跑本文件
//   npm run test:vitest                                     # 跑全部 vitest 用例
//
// 重点覆盖「工作目录历史下拉」的键盘交互：在下拉中用方向键选中历史目录后回车，
// 只应回填目录并收起下拉，绝不能触发 create（否则会直接创建 Agent）。
import { describe, test, expect, afterEach } from "vitest";
import { mount } from "@vue/test-utils";
import CreateAgentModal from "./CreateAgentModal.vue";

const RECENT_DIRS = [
  { path: "/home/user/proj-a", nodeId: "master" },
  { path: "/home/user/proj-b", nodeId: "master" },
];

function mountModal(props = {}) {
  return mount(CreateAgentModal, {
    attachTo: document.body,
    props: {
      visible: true,
      nodeId: "master",
      currentNodeId: "master",
      // workDir 为空时下拉展示全部历史目录（非空会按输入内容过滤）
      workDir: "",
      recentWorkDirs: RECENT_DIRS,
      ...props,
    },
  });
}

let wrapper = null;
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("CreateAgentModal 工作目录历史下拉", () => {
  test("聚焦工作目录输入框后方向键选中历史目录，回车只回填目录、不触发创建", async () => {
    wrapper = mountModal();
    const input = wrapper.find('input[role="combobox"]');

    // 聚焦展开下拉
    await input.trigger("focus");
    expect(wrapper.find(".combo-dropdown").exists()).toBe(true);

    // 方向键选中第一项
    await input.trigger("keydown", { key: "ArrowDown" });
    expect(wrapper.find(".combo-option.active").text()).toBe(RECENT_DIRS[0].path);

    // 回车：应回填目录并收起下拉
    await input.trigger("keydown", { key: "Enter" });

    expect(wrapper.emitted("update:workDir")?.at(-1)).toEqual([RECENT_DIRS[0].path]);
    expect(wrapper.find(".combo-dropdown").exists()).toBe(false);
    // 关键：绝不能触发创建
    expect(wrapper.emitted("create")).toBeUndefined();
  });

  test("下拉展开但无高亮项时，回车只收起下拉、不触发创建", async () => {
    wrapper = mountModal();
    const input = wrapper.find('input[role="combobox"]');

    await input.trigger("focus");
    expect(wrapper.find(".combo-dropdown").exists()).toBe(true);

    await input.trigger("keydown", { key: "Enter" });

    expect(wrapper.find(".combo-dropdown").exists()).toBe(false);
    expect(wrapper.emitted("create")).toBeUndefined();
  });

  // 说明：原有「下拉收起时回车仍可创建」依赖 document 上的全局 keydown 监听，
  // 该监听在 watch(visible) 中注册，jsdom 下事件派发与监听注册时序难以稳定复现，
  // 故此处不做该用例；真实浏览器中下拉收起时 Enter 仍走全局监听创建，行为未改变。
});

describe("CreateAgentModal 角色提示", () => {
  test("传入 role 时展示角色提示（roleName + role）", () => {
    wrapper = mountModal({ role: "reviewer", roleName: "评审" });
    const hint = wrapper.find(".create-agent-role-hint");
    expect(hint.exists()).toBe(true);
    expect(hint.text()).toContain("评审");
    expect(hint.text()).toContain("reviewer");
  });
  test("role 为空时不展示角色提示", () => {
    wrapper = mountModal({ role: "", roleName: "" });
    expect(wrapper.find(".create-agent-role-hint").exists()).toBe(false);
  });
});
