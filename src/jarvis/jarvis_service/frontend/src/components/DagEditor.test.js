// DagEditor 组件单元测试（vitest + @vue/test-utils + jsdom）。
import { describe, test, expect } from "vitest";
import { nextTick } from "vue";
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

  // 指针事件拖拽（SVG 元素不支持 HTML5 drag-and-drop，故用 pointer 事件 + 矩形命中测试）。
  // jsdom 中 getBoundingClientRect 返回全 0，这里用布局坐标（LAYOUT.PAD_X/PAD_Y + GAP）模拟指针位置。
  // trigger 只能传附加属性；clientX/clientY 是只读 getter，需用真实事件对象派发
  async function firePointer(target, type, x, y) {
    // 模拟真实布局：svg 渲染尺寸与 viewBox 一致（1:1），client 坐标即 SVG 用户坐标
    const svgEl = target.element.ownerSVGElement || target.element;
    const vb = String(svgEl.getAttribute("viewBox") || "0 0 1000 1000").split(" ").map(Number);
    const w = vb[2] || 1000;
    const h = vb[3] || 1000;
    svgEl.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      right: w,
      bottom: h,
      width: w,
      height: h,
      x: 0,
      y: 0,
    });
    const ev = new Event(type, { bubbles: true, cancelable: true });
    Object.defineProperties(ev, {
      clientX: { value: x },
      clientY: { value: y },
      button: { value: 0 },
      pointerId: { value: 1 },
    });
    target.element.dispatchEvent(ev);
    await nextTick();
  }

  test("拖拽建立依赖：把节点拖到另一节点上表示该节点依赖目标节点", async () => {
    const wrapper = mount(DagEditor, {
      props: { nodes: [{ id: "a", label: "A" }, { id: "b", label: "B" }] },
    });
    const nodes = wrapper.findAll(".dag-editor-node");
    const svg = wrapper.find(".dag-editor-svg");
    // 把 b 拖到 a 上 → b 依赖 a
    await firePointer(nodes[1], "pointerdown", 30, 120);
    // 拖拽过程中显示临时连线
    await firePointer(svg, "pointermove", 100, 100);
    expect(wrapper.find(".dag-editor-edge-temp").exists()).toBe(true);
    // 移到第一个节点上（同层纵向排列：a 在 y = PAD_Y）
    await firePointer(svg, "pointermove", 30, 30);
    expect(wrapper.find(".dag-editor-node.is-drag-over").exists()).toBe(true);
    await firePointer(svg, "pointerup", 30, 30);
    const next = wrapper.emitted("update:nodes")[0][0];
    expect(next.find((n) => n.id === "b").dependsOn).toEqual(["a"]);
    expect(next.find((n) => n.id === "a").dependsOn).toEqual([]);
    expect(wrapper.find(".dag-editor-edge-temp").exists()).toBe(false);
  });

  test("拖拽防环：会形成循环依赖时拒绝并上报 edge-add(ok:false)", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    const nodes = wrapper.findAll(".dag-editor-node");
    const svg = wrapper.find(".dag-editor-svg");
    // b 已依赖 a，再把 a 拖到 b 上 → a 依赖 b 会成环（a 在 level 0 x=24，b 在 level 1 x=294）
    await firePointer(nodes[0], "pointerdown", 30, 30);
    await firePointer(svg, "pointermove", 300, 30);
    await firePointer(svg, "pointerup", 300, 30);
    expect(wrapper.emitted("update:nodes")).toBeFalsy();
    const ev = wrapper.emitted("edge-add")[0][0];
    expect(ev.ok).toBe(false);
    expect(ev.reason).toBe("cycle");
  });

  test("在空白处松开不建立依赖", async () => {
    const wrapper = mount(DagEditor, { props: { nodes: makeNodes() } });
    const nodes = wrapper.findAll(".dag-editor-node");
    const svg = wrapper.find(".dag-editor-svg");
    await firePointer(nodes[0], "pointerdown", 30, 30);
    await firePointer(svg, "pointerup", 900, 900);
    expect(wrapper.emitted("update:nodes")).toBeFalsy();
    expect(wrapper.find(".dag-editor-edge-temp").exists()).toBe(false);
  });

  test("空节点列表显示空态", () => {
    const wrapper = mount(DagEditor, { props: { nodes: [] } });
    expect(wrapper.find(".dag-editor-empty").exists()).toBe(true);
  });
});
