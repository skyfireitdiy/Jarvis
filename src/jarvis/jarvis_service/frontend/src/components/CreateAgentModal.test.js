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
describe("CreateAgentModal 高级选项", () => {
  const TOOL_OPTIONS = ["execute_script", "read_file", "write_file"];
  const RULE_OPTIONS = ["builtin:code_style", "project:legacy_rule"];
  test("高级选项默认折叠", () => {
    wrapper = mountModal();
    const details = wrapper.find("details.create-agent-advanced");
    expect(details.exists()).toBe(true);
    expect(details.attributes("open")).toBeUndefined();
    expect(details.find("summary").text()).toContain("高级选项");
  });
  test("输入系统提示词时 emit update:systemPrompt", async () => {
    wrapper = mountModal();
    const textarea = wrapper.find(".create-agent-advanced .advanced-textarea");
    await textarea.setValue("你是评审助手");
    expect(wrapper.emitted("update:systemPrompt")?.at(-1)).toEqual(["你是评审助手"]);
  });
  test("工具/规则四个字段均为「快速过滤输入 + 勾选网格」", () => {
    wrapper = mountModal({ toolOptions: TOOL_OPTIONS, ruleOptions: RULE_OPTIONS });
    const filters = wrapper.findAll(".create-agent-advanced .advanced-quick-filter");
    // 顺序：toolAllow / toolDeny / ruleAllow / ruleDeny
    expect(filters.length).toBe(4);
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    expect(grids.length).toBe(4);
    // 工具候选：前两个网格各 3 个勾选框；规则候选：后两个网格各 2 个勾选框
    expect(grids[0].findAll('input[type="checkbox"]').length).toBe(3);
    expect(grids[1].findAll('input[type="checkbox"]').length).toBe(3);
    expect(grids[2].findAll('input[type="checkbox"]').length).toBe(2);
    expect(grids[3].findAll('input[type="checkbox"]').length).toBe(2);
  });
  test("勾选/取消勾选时 emit 逗号分隔的 update 事件", async () => {
    wrapper = mountModal({ toolOptions: TOOL_OPTIONS, ruleOptions: RULE_OPTIONS });
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    // 工具白名单：勾选 read_file
    const toolAllowBoxes = grids[0].findAll('input[type="checkbox"]');
    await toolAllowBoxes[1].setValue(true);
    expect(wrapper.emitted("update:toolAllow")?.at(-1)).toEqual(["read_file"]);
    // 工具黑名单：勾选 execute_script
    const toolDenyBoxes = grids[1].findAll('input[type="checkbox"]');
    await toolDenyBoxes[0].setValue(true);
    expect(wrapper.emitted("update:toolDeny")?.at(-1)).toEqual(["execute_script"]);
    // 规则白名单：勾选 builtin:code_style
    const ruleAllowBoxes = grids[2].findAll('input[type="checkbox"]');
    await ruleAllowBoxes[0].setValue(true);
    expect(wrapper.emitted("update:ruleAllow")?.at(-1)).toEqual(["builtin:code_style"]);
    // 规则黑名单：勾选 project:legacy_rule
    const ruleDenyBoxes = grids[3].findAll('input[type="checkbox"]');
    await ruleDenyBoxes[1].setValue(true);
    expect(wrapper.emitted("update:ruleDeny")?.at(-1)).toEqual(["project:legacy_rule"]);
  });
  test("取消勾选时从已选值中移除", async () => {
    wrapper = mountModal({
      toolOptions: TOOL_OPTIONS,
      toolAllow: "read_file,write_file",
    });
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    const boxes = grids[0].findAll('input[type="checkbox"]');
    // 候选顺序 execute_script / read_file / write_file；read_file 已勾选
    expect(boxes[1].element.checked).toBe(true);
    expect(boxes[2].element.checked).toBe(true);
    await boxes[1].setValue(false);
    expect(wrapper.emitted("update:toolAllow")?.at(-1)).toEqual(["write_file"]);
  });
  test("快速过滤按名称子串筛选候选（不区分大小写）", async () => {
    wrapper = mountModal({ toolOptions: TOOL_OPTIONS, ruleOptions: RULE_OPTIONS });
    const filters = wrapper.findAll(".create-agent-advanced .advanced-quick-filter");
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    await filters[0].setValue("READ");
    const names = grids[0]
      .findAll(".advanced-check span")
      .map((el) => el.text());
    expect(names).toEqual(["read_file"]);
    // 无匹配时展示空态提示
    await filters[0].setValue("no-such-tool");
    expect(grids[0].findAll(".advanced-check").length).toBe(0);
    expect(grids[0].find(".advanced-hint").text()).toBe("无匹配工具");
  });
  test("回显 props：已选值勾选，系统提示词回显", () => {
    wrapper = mountModal({
      systemPrompt: "提示词",
      toolOptions: TOOL_OPTIONS,
      ruleOptions: RULE_OPTIONS,
      toolAllow: "read_file,execute_script",
      toolDeny: "write_file",
      ruleAllow: "builtin:code_style",
      ruleDeny: "project:legacy_rule",
    });
    expect(wrapper.find(".create-agent-advanced .advanced-textarea").element.value).toBe("提示词");
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    const checkedNames = (grid) =>
      grid
        .findAll(".advanced-check")
        .filter((l) => l.find('input[type="checkbox"]').element.checked)
        .map((l) => l.find("span").text());
    expect(checkedNames(grids[0])).toEqual(["execute_script", "read_file"]);
    expect(checkedNames(grids[1])).toEqual(["write_file"]);
    expect(checkedNames(grids[2])).toEqual(["builtin:code_style"]);
    expect(checkedNames(grids[3])).toEqual(["project:legacy_rule"]);
  });
  test("已选但不在候选列表中的值（如插件预填）仍展示且可取消勾选", async () => {
    wrapper = mountModal({
      toolOptions: [],
      ruleOptions: [],
      toolAllow: "read_file",
    });
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    // 候选为空但已选值仍展示为勾选态
    const boxes = grids[0].findAll('input[type="checkbox"]');
    expect(boxes.length).toBe(1);
    expect(boxes[0].element.checked).toBe(true);
    await boxes[0].setValue(false);
    expect(wrapper.emitted("update:toolAllow")?.at(-1)).toEqual([""]);
  });
  test("候选为空且无已选值时展示空态提示", () => {
    wrapper = mountModal({ toolOptions: [], ruleOptions: [] });
    const grids = wrapper.findAll(".create-agent-advanced .advanced-check-grid");
    expect(grids[0].find(".advanced-hint").text()).toBe("无可用工具");
    expect(grids[2].find(".advanced-hint").text()).toBe("无可用规则");
  });
});
