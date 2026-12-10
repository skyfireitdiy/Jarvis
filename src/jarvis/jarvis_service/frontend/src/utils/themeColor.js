/**
 * 主题色工具模块
 * 用户只选一个基础色，这里从它推导出整套强调色系（accent / glow / subtle / border / 渐变），
 * 以 CSS 变量形式注入根元素。背景、文字等中性色保持深色主题不变，只让强调色跟随主色。
 */

// 默认主色（与 style.css :root 的 --color-accent 一致）
export const DEFAULT_THEME_COLOR = '#20c8ff'

// 预设色板：给用户几个常用选择，也可自定义
export const THEME_COLOR_PRESETS = [
  { name: '冰蓝', value: '#20c8ff' },
  { name: '靛紫', value: '#8b7bff' },
  { name: '青绿', value: '#2ee6a6' },
  { name: '琥珀', value: '#ffb020' },
  { name: '玫红', value: '#ff5d9e' },
  { name: '赤红', value: '#ff5d6c' }
]

/**
 * 归一化用户输入的颜色：只接受 #rgb / #rrggbb，统一转小写 #rrggbb；非法返回 null。
 */
export function normalizeHexColor(value) {
  const raw = String(value || '').trim()
  if (!raw) return null
  let hex = raw.startsWith('#') ? raw.slice(1) : raw
  if (/^[0-9a-fA-F]{3}$/.test(hex)) {
    hex = hex
      .split('')
      .map((c) => c + c)
      .join('')
  }
  if (!/^[0-9a-fA-F]{6}$/.test(hex)) return null
  return `#${hex.toLowerCase()}`
}

/** #rrggbb -> { r, g, b }（0~255） */
export function hexToRgb(hex) {
  const normalized = normalizeHexColor(hex)
  if (!normalized) return null
  const int = parseInt(normalized.slice(1), 16)
  return {
    r: (int >> 16) & 0xff,
    g: (int >> 8) & 0xff,
    b: int & 0xff
  }
}

/** #rrggbb + alpha -> rgba(r, g, b, a) */
export function hexToRgba(hex, alpha) {
  const rgb = hexToRgb(hex)
  if (!rgb) return null
  const a = Math.min(1, Math.max(0, Number(alpha)))
  return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${a})`
}

/**
 * 运行时读取当前主题强调色（跟随用户选择的主题色）。
 * 用于 canvas / SVG 属性等 CSS 变量不生效的场景，读取失败时回退默认色。
 */
export function resolveAccentColor() {
  if (typeof window === 'undefined' || !document?.documentElement) return DEFAULT_THEME_COLOR
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue('--color-accent')
    .trim()
  return normalizeHexColor(value) || DEFAULT_THEME_COLOR
}

/**
 * 从基础色推导整套强调色 CSS 变量。
 * 返回的对象可直接展开到 :style 上（键名以 -- 开头）。
 */
export function buildThemeColorVars(baseColor) {
  const base = normalizeHexColor(baseColor) || DEFAULT_THEME_COLOR
  return {
    '--color-accent': base,
    '--color-accent-secondary': base,
    '--color-accent-glow': hexToRgba(base, 0.15),
    '--color-accent-subtle': hexToRgba(base, 0.08),
    '--color-bg-hover': hexToRgba(base, 0.08),
    '--color-border': hexToRgba(base, 0.25),
    '--color-border-active': base,
    '--color-border-subtle': hexToRgba(base, 0.15),
    '--color-info': base,
    '--gradient-accent': `linear-gradient(135deg, ${base} 0%, var(--color-success) 100%)`,
    '--gradient-blue': `linear-gradient(135deg, ${hexToRgba(base, 0.55)} 0%, ${base} 100%)`
  }
}
