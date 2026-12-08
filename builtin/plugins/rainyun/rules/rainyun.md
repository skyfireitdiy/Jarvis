---
name: rainyun
description: 当用户需要查看/管理雨云（RainYun）云服务器时触发。凡用户言及「雨云」「rainyun」「云服务器」「RCS」「查我的服务器」「重启/关机/开机某实例」「看服务器监控/密码」时触发。不触发：管理其他云厂商（阿里云/腾讯云/AWS 等）；仅讨论云概念不涉及雨云操作。
license: MIT
---
# 雨云（RainYun）规则

## 规则简介

雨云（RainYun）云服务器（RCS）管理能力，通过 `rainyun` CLI 命令使用。
API key 从环境变量 `RAINYUN_API_KEY` 读取，无需在命令中传 key。

## 何时使用

- 用户要查看自己的云服务器列表 / 某实例详情；
- 用户要对某实例执行启动 / 关闭 / 重启；
- 用户要查看某实例的历史监控或机器登录密码。

## 你必须遵守的原则

- **必须**：先用 `rainyun list` 确认实例 ID 与状态，再执行写操作（start/stop/reboot）。
- **必须**：写操作（启动 / 关闭 / 重启）前与用户确认目标实例 ID，
  避免误操作生产服务器。
- **必须**：命令失败时读取 stderr 的错误信息（如未配置 key、权限不足、
  实例不存在），如实反馈，不要臆测成功。
- **禁止**：在未确认实例 ID 的情况下批量执行写操作。
- **禁止**：把 `RAINYUN_API_KEY` 的值打印到对话或日志中。

## 命令速查

```bash
rainyun list                    # 列出云服务器（表格）
rainyun list --json             # 列表（JSON）
rainyun list --rgpu             # 列出 GPU 云服务器
rainyun show <id>               # 实例详情
rainyun start <id>              # 启动
rainyun stop <id>               # 关闭
rainyun reboot <id>             # 重启
rainyun monitor <id> --minutes 60   # 最近 60 分钟监控
rainyun password <id>           # 查看机器登录密码
```

## 环境准备

若命令报「未配置雨云 API key」，提示用户设置环境变量：

```bash
export RAINYUN_API_KEY="<你的雨云 API Key>"
```

API key 在雨云控制台「用户 / API 密钥」处创建，需具备 `rcs:read`（读）、
`rcs:control`（启停）、`rcs:monitor:read`（监控）、`rcs:credentials:read`（密码）
等相应权限。
