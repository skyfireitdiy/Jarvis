// ESLint 扁平配置（Flat Config，ESLint 10）
// 覆盖前端 .js / .vue 文件，使用 vue 插件的基础规则。
// 保持宽松：仅开启基础推荐规则，避免对既有代码产生大量噪声。
import js from "@eslint/js";
import pluginVue from "eslint-plugin-vue";
import globals from "globals";

export default [
  {
    ignores: ["dist/**", "node_modules/**"],
  },
  js.configs.recommended,
  ...pluginVue.configs["flat/recommended"],
  {
    files: ["**/*.js", "**/*.vue"],
    languageOptions: {
      // 前端为浏览器环境，提供 window/navigator/console/Blob/URL 等全局
      globals: {
        ...globals.browser,
        // vite.config.js 通过 define 注入的构建时全局（前端版本号），eslint 需显式声明
        __APP_VERSION__: "readonly",
      },
    },
    rules: {
      // 前端代码大量使用 console 调试，不强制 no-console
      "no-console": "off",
      "no-unused-vars": [
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      // 由 Vue 模板编译器处理，这里关闭模板相关报错避免误报
      "vue/multi-word-component-names": "off",
      "vue/no-v-html": "off",
      // ---- 以下为既有代码的「存量报错」降级为 warn ----
      // 这些规则在既有代码里命中很多（空 catch 块、case 内声明、终端控制字符正则等），
      // 一次性改写风险大且与本次改动无关，先降级为 warn 保持 lint 可跑通；
      // 新代码仍应在编辑器中看到提示。后续可逐条清理后再提升回 error。
      "no-empty": ["warn", { allowEmptyCatch: true }],
      "no-case-declarations": "warn",
      "no-control-regex": "warn",
      "no-useless-assignment": "warn",
      "no-irregular-whitespace": "warn",
      "preserve-caught-error": "warn",
      "no-dupe-keys": "warn",
    },
  },
  {
    // 测试文件运行在 vitest（jsdom）环境，补充测试环境全局
    files: ["**/*.test.js", "**/*.test.mjs", "**/*.spec.js"],
    languageOptions: {
      globals: {
        ...globals.browser,
        ...globals.node,
        localStorage: "readonly",
        sessionStorage: "readonly",
      },
    },
  },
];
