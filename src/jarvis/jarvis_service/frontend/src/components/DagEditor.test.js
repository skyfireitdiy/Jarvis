// DagEditor 组件单元测试（vitest + @vue/test-utils + jsdom）。
import { describe, test, expect } from "vitest";
import { mount } from "@vue/test-utils";
import DagEditor from "./DagEditor.vue";

function makeNodes() {
  return [
    { id: "a", label: "A", sublabel: "plan", dependsOn: [] },
    { id: "b", label: "B", sublabel: "build", dependsOn: ["a"] },
  ];
}

describe("DagEditor", () => {
  test("渲染节点与连线", () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    expect(wrapper.findAll(".dag-editor-node")).toHaveLength(2);
    expect(wrapper.findAll(".dag-editor-edge")).toHaveLength(1);
    expect(wrapper.text()).toContain("A");
    expect(wrapper.text()).toContain("B");
  });

  test("兼容 stage/depends_on 写法", () => {
    const wrapper = mount(DagEditor, {
      props: {
        nodes: [
          { stage: "x", depends_on: [] },
          { stage: "y", depends_on: ["x"] },
        ],
      },
    });
    expect(wrapper.findAll(".dag-editor-node")).toHaveLength(2);
    expect(wrapper.findAll(".dag-editor-edge")).toHaveLength(1);
  });

  test("点击节点触发 update:selected", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    await wrapper.findAll(".dag-editor-node")[1].trigger("click");
    expect(wrapper.emitted("update:selected")).toBeTruthy();
    expect(wrapper.emitted("update:selected")[0]).toEqual(["b"]);
  });

  test("新增节点：追加 nodeN 并选中", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    await wrapper.find(".dag-editor-toolbar .dag-editor-btn:last-of-type").trigger("click");
    const emitted = wrapper.emitted("update:nodes");
    expect(emitted).toBeTruthy();
    const next = emitted[0][0];
    expect(next).toHaveLength(3);
    expect(next[2].id).toBe("node1");
    expect(wrapper.emitted("update:selected")[0]).toEqual(["node1"]);
  });

  test("删除节点：清理其它节点对它的依赖", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    // 点击第一个节点右上角 ×
    await wrapper.findAll(".dag-editor-node-del")[0].trigger("click");
    const next = wrapper.emitted("update:nodes")[0][0];
    expect(next.map((n) => n.id)).toEqual(["b"]);
    expect(next[0].dependsOn).toEqual([]);
  });

  test("拖拽建立依赖：被拖节点成为目标节点的前置依赖", async () => {
    const wrapper = mount(DagEditor, {
      props: { nodes: [{ id: "a", label: "A" }, { id: "b", label: "B" }] },
    });
    const nodes = wrapper.findAll(".dag-editor-node");
    await nodes[0].trigger("dragstart");
    await nodes[1].trigger("drop");
    const next = wrapper.emitted("update:nodes")[0][0];
    expect(next.find((n) => n.id === "b").dependsOn).toEqual(["a"]);
  });

  test("拖拽防环：会形成循环依赖时拒绝并上报 edge-add(ok:false)", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    const nodes = wrapper.findAll(".dag-editor-node");
    // b 已依赖 a，再拖 b 到 a 会成环
    await nodes[1].trigger("dragstart");
    await nodes[0].trigger("drop");
    expect(wrapper.emitted("update:nodes")).toBeFalsy();
    const ev = wrapper.emitted("edge-add")[0][0];
    expect(ev.ok).toBe(false);
    expect(ev.reason).toBe("cycle");
  });

  test("空节点列表显示空态", () => {
    const wrapper = mount(DagEditor, { props: { nodes: [] } });
    expect(wrapper.find(".dag-editor-empty").exists()).toBe(true);
  });
});
