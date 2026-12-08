# 上游源码与接口审阅

审阅日期：2026-12-08（中国标准时间）。审阅对象是源码和公开实现；未登录用户账号，未推断平台向所有用户开放的权限。

## 固定来源

- 桥接仓库：[gfydfhcf/wechat-ilink-muse-bridge](https://github.com/gfydfhcf/wechat-ilink-muse-bridge)。克隆版本 `bc56ff67e7edea1968c9c7620743baff2055cefc`，2026-11-23，提交说明为修复静默发送、增加回显检测并升级 channel_version 到 2.4.10。重点阅读 README、AGENTS、SECURITY、ilink.py、daemon.py、examples/muse-hook 及测试。
- 腾讯参考：[Tencent/openclaw-weixin](https://github.com/Tencent/openclaw-weixin)，核对时 main 为 `ffc7ae1686e84da944579af37f4fbef522183688`。阅读 README、src/api/api.ts、types.ts、session-guard.ts；只作接口交叉核对，没有复制其 TypeScript 源码。
- Python 客户端原文件 SHA256：`e5320c5d816448a8e969f33c98e6713212cfb54df724d21ac61837ad197f3a56`。`vendor/ilink.py` 应保持该校验值。

## 许可和复用决定

桥接仓库的 [LICENSE](https://github.com/gfydfhcf/wechat-ilink-muse-bridge/blob/bc56ff67e7edea1968c9c7620743baff2055cefc/LICENSE) 是 MIT，版权属于 gfydfhcf（2026）。本项目保留整份许可与原版权，复用客户端和 Hook 示例，不把作者的整套 AGENTS 部署指令当成当前项目的授权。上游的软件许可不等于微信账号接入资格，也不保证 Muse 向普通用户开放 Hook。

## Muse 实际接入边界

上游称接入 Meta Muse，源码真正使用的是 `source "$HATCH_HOOK_RUNTIME"` 后调用 `wake` / `silent`，由 Muse 调度 worker。没有提供可供任意桌面应用调用的公开 Muse HTTP/SDK 接口、账号 OAuth 客户端或通用 Hook 注册 API。现有 Hook 方案依赖执行环境能共享 pending 队列、调用 Python，并提供 bash、jq、flock 等工具。

本机发现 `/Applications/Muse.app`（应用版本 15.0），但当前进程没有 `HATCH_HOOK_RUNTIME`，未发现 muse CLI，系统缺少独立的 `flock` 工具。**因此这台电脑的 Muse 桌面端不能仅凭安装状态就被判定“可接入”。** 本项目不读取 Muse 私有数据库、登录令牌或逆向内部 IPC，也不把普通模型回声称为 Muse 回复。

交付方案是把 Muse 相关部分独立成可导出的固定版本接入包，让具备权限的 Muse 在它自身运行环境部署；扫码在那个环境重新执行，避免迁移本机凭证。由于不能凭空生成 Muse 的 Hook 注册工具，真正的一键 Muse 安装仍是下一阶段需要平台确认的工作。

## iLink 能力和约束

[上游 README 的限制](https://github.com/gfydfhcf/wechat-ilink-muse-bridge/blob/bc56ff67e7edea1968c9c7620743baff2055cefc/README.md) 与 [腾讯协议类型](https://github.com/Tencent/openclaw-weixin/blob/ffc7ae1686e84da944579af37f4fbef522183688/src/api/types.ts) 表明当前通道围绕 bot 的消息收发、context_token、长轮询和媒体操作。本次审阅的端点没有主号好友历史、通讯录或朋友圈读取能力。这里的结论限定于所审阅的实现，不宣称对所有未来协议作出保证。

| 环节 | 已核实情况 | 本项目处理 |
| --- | --- | --- |
| 授权 | 上游 get_bot_qrcode / get_qrcode_status；腾讯新版还有账号绑定、实名/PIN 等分支 | 实现基本二维码等待、确认、取消、过期；额外验证明确暂停，不追随任意服务端跳转，不代填 PIN |
| 接收 | getupdates 长轮询，消息类型 USER/BOT，带消息 ID 与 context_token | 仅主人文字测试；陌生人不进入队列；附件不下载 |
| 发送 | sendmessage 返回 HTTP 200 或 ret:0 不足以证明手机收到 | 复用上游强制 message_id 检查；手机回发随机码才标记双向核验通过 |
| 会话 | 腾讯用 errcode:-14 表示 stale，session-guard 采用一小时暂停；旧 Python 多读 code | 外层归一化 errcode/code/ret 的 -14；沿用上游一小时 stale 窗口语义，并采用指数退避探测，不把首次 -14 当作必须重扫 |
| 限额和权限 | 没有核实到面向所有第三方的固定通用额度或开放资格保证 | 不承诺可用性、固定登录寿命、全天主动推送额度；遇到平台拒绝显示中文错误 |
| 可靠性 | 上游 Hook 先落盘再 commit，daemon 是示例且至少一次投递 | 本机另用 SQLite 事务先落盘，去重；不把示例 daemon 当成生产服务 |

当前客户端仍可能因为服务端新增验证步骤、请求头要求、baseurl 路由或额度策略而无法实际登录/发送；必须真机验收，不能用 mock 通过代替平台兼容性结论。接口返回动态 baseurl 的跨主机路由本版不自动接受，需审核官方目标后再扩展。

## 值得保留和修正的内容

保留：主人白名单、消息 ID 去重、发送幂等账本、发送 intent、严格 message_id 判断、权限受限的状态文件和 Hook 的队列恢复机制。

外层改进：限时随机验证码替代首个发信人绑定；二维码可视化；文字模式屏蔽媒体下载；应用错误不能被误当空轮询；网络重连和出站重发分开；本机 API 加访问验证；Muse 未验证状态始终可见。

不会默认复用：上游自动升级/订阅、无 token 兜底主动重发、出站语音实验、未校验跳转、读取其他主号聊天的任何声称。上游 SECURITY 声称尚无 release，与 README 中 release 更新功能存在时间性差异，因此固定源码版本而不据此自动更新。

[Issue #8](https://github.com/gfydfhcf/wechat-ilink-muse-bridge/issues/8) 截至审阅仍 open；维护代码已有加强，但 issue 的存在和本机 mock 测试都不足以证明腾讯通道的手机送达问题已经解决。
