# Muse for WeChat

独立、中文、面向普通用户的微信机器人连接器 MVP。版本 0.1.0。

本项目已经实现可运行的本机图形界面与真实 iLink 适配器，也提供完全离线的模拟演示。**目前验证完成的是本机软件、协议模拟与微信文字测试流程；真实微信扫码收发和真实 Muse worker 回复仍需用户账号及兼容的 Muse Hook 环境验收。** 不把回声测试、环境文件存在或导出接入包当作“Muse 已连接”。

## 普通用户怎么使用

Mac Apple Silicon 体验包可从 [GitHub 开发体验版](https://github.com/MakaylaChen/muse-for-wechat/releases/tag/v0.1.0) 下载，本地构建后位于 `dist/`：

1. 打开 `Muse-for-WeChat-0.1.0-macOS-arm64.dmg`，将 Muse for WeChat 拖到 Applications，再双击打开。也可解压同名 ZIP 后直接打开应用。
2. 浏览器会打开本机中文控制台。运行环境已包含在应用中，不需要装 Python、填写 API key 或运行命令。
3. 可先点击“体验离线演示”，测试全部流程，不登录微信。演示有醒目标记，数据与真实模式隔离。
4. 真实模式点击“开始连接”，用微信扫描二维码并确认。微信账号是否具备机器人接入资格由平台决定；如果要求额外实名/PIN，请走微信官方流程，本版不代填或绕过。
5. 把界面显示的完整主人验证码发给机器人，10 分钟内匹配才绑定。不要把验证码分享给别人。
6. 点击“启动微信通道测试”，给机器人发一句文字，它会回复“测试回声”。点击“发送测试消息”，手机收到后，将消息中的测试码原样发回；界面显示“已通过”才完成双向核验。
7. 要让回复来自真正的 Muse，请先停止通道测试，导出“Muse 接入包”，在具备 Hook 能力的 Muse 中按包内说明部署并重新授权。**本机安装 Muse.app 不代表有可调用的 Muse 接口，也不自动授予远端 Muse 读取本机文件的权限。**

应用通过 `127.0.0.1` 打开本机页面，不是托管网站。关闭浏览器窗口后程序仍运行，再次双击应用可以恢复原控制台；请点击“退出程序”结束。网络请求正在进行时，停止需要等待该请求结束；轮询约 40 秒内，发送最坏约 85 秒。重新授权会清除本机连接凭证、主人绑定和测试队列，需要重新扫码。

这是开发体验包，使用临时本机代码签名，**没有 Apple Developer ID 签名和公证**。不建议作为面向陌生用户的正式发行版；系统如拦截，应通过系统正常的隐私与安全设置审查来源，不提供关闭系统防护的脚本。Windows/Linux 的源码与打包入口已提供，本次未构建或实测这些平台。

## 现在具备什么

| 功能 | 实现与验证边界 |
| --- | --- |
| 可视化启动与安装 | 已生成 Mac 应用；打开本机浏览器控制台，不需要用户配置开发环境 |
| Muse 检测 | 分别检测应用安装、Linux 环境、`HATCH_HOOK_RUNTIME`、bash/jq/flock/timeout/python3；不据此宣称真实会话已连通 |
| 微信扫码 | 真实 iLink 适配器；二维码在本机生成/展示，支持常见等待/确认/过期状态；真机未验收 |
| 主人绑定 | 限时随机验证码；不采用上游“首个发信人即主人”方案 |
| 连接状态 | 未连接、等待扫码、等待验证、已授权、测试中、重连、授权失效、停止、中文错误 |
| 文字收发测试 | 主人白名单、回声测试、主动测试消息、手机回发随机码；服务端受理不等于手机收到 |
| 自动重连 | 网络失败指数退避加随机抖动，最长约 31 秒；恢复后更新状态；会话失效要求重新授权 |
| 消息可靠性 | SQLite 先落盘后提交游标，入站去重；发送意图先落盘；结果不明确时保留记录，不自动重发 |
| Muse 接入 | 导出固定版本的上游 Hook 驱动与验证码绑定脚本、worker 约定；需要真实 Muse 环境部署，尚无通用桌面 API |
| 本机保护 | 单实例锁、只监听回环、每次启动独立访问密钥、Host/Origin 校验、无跨域开放、状态页不暴露聊天正文/微信凭证 |

仅支持主动发给**独立机器人身份**的消息。不能读取主号所有好友聊天、通讯录、朋友圈。没有微信逆向协议、主号接管、自动扩权或验证绕过。第一版仅开放文字联调，不开放群聊、媒体下载、语音发送、上游自动更新或任意联系人自动回复。

## 开发启动

Python 3.10+；本次实测为 Python 3.14.7 / macOS arm64。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py         # 真实 iLink 模式，打开本机页面
.venv/bin/python run.py --demo  # 不访问微信的模拟模式
```

macOS 源码目录也提供 `Start.command`，双击可准备虚拟环境并启动，首次需要网络和现成的 Python；普通用户优先使用内含运行环境的安装包。Windows 使用 `.venv\Scripts\python.exe` 替换上述命令中的 `.venv/bin/python`。

默认凭证与测试消息数据在 macOS `~/Library/Application Support/Muse for WeChat/live`；演示在旁边的 `demo`。Windows 为 `%LOCALAPPDATA%/Muse for WeChat`，Linux 为 `$XDG_DATA_HOME/muse-for-wechat` 或 `~/.local/share/muse-for-wechat`。可用 `MFW_DATA_DIR` 指定私有位置；不要放在 iCloud/共享或同步目录。目录限制为本用户访问；这是权限保护，**不是数据库加密**。测试消息、引用缓存会落盘，退出不会自动删除；需要清理时先退出程序，再删除对应模式的数据目录。重授权不等于清除全部历史缓存。

## 测试与打包

```bash
.venv/bin/python -m unittest discover -s tests -v
# 可选：安装 playwright，使用本机已有 Chrome 做页面操作测试
.venv/bin/python -m pip install playwright==1.65.3
.venv/bin/python tests/ui_smoke.py ui-results

.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python scripts/build.py       # 当前操作系统的独立运行包
.venv/bin/python scripts/build.py --dmg # macOS 额外生成拖拽安装盘
```

详细验证结果见 [测试记录](docs/VALIDATION.md)，架构与限制见 [开发说明](docs/DEVELOPMENT.md)，源码及接口审阅见 [上游审阅](docs/UPSTREAM_REVIEW.md)，独立小红书项目方向见 [后续规划](docs/RED_ROADMAP.md)。

## 代码来源与许可

本项目新增代码采用 MIT。`vendor/ilink.py` 与 `vendor/muse-hook/` 来自 [gfydfhcf/wechat-ilink-muse-bridge](https://github.com/gfydfhcf/wechat-ilink-muse-bridge)，固定于 `bc56ff67e7edea1968c9c7620743baff2055cefc`，原样保留上游 MIT 版权和许可。适配与安全改进在外层实现；不从 main 自动下载替换代码。详见 [第三方声明](THIRD_PARTY_NOTICES.md)。

这不是 Meta、腾讯或微信官方产品；“Muse for WeChat”是本项目工作名称，不表示获得平台背书。
