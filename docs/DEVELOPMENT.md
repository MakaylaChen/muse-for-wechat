# 开发说明

## 文件职责

`muse_wechat/core.py`：状态机、真实/模拟适配器、验证码绑定、SQLite 收件队列、重连策略、接入包导出。真实模式调用固定版 Python iLink 客户端，适配改动放在外层，便于比对上游。

`muse_wechat/server.py`：回环 HTTP 服务、每次启动独立访问密钥、Host/Origin 校验、单实例锁、浏览器启动与退出。再次打开正在运行的应用会恢复原控制台；其地址暂存在私有数据目录的 `ui-access.json`（0600），退出后删除，不能分享该文件。没有远端管理接口、任意文件读写接口或任意 shell 命令入口。

`web/`：无第三方网页依赖的中文界面。数据用 textContent 显示；不把微信内容写入 innerHTML。访问密钥首次通过 URL fragment 交给页面后立即清除地址中的 fragment，保存在当前标签的 sessionStorage；API 请求用 header 传递，日志不打印。不是抵御同一操作系统账户下所有恶意软件的边界。

`vendor/`：上游未修改源码和版权。`assets/`：导出的 Muse 安装约定和验证码绑定脚本。导出白名单只包含代码/说明，不包含任何本机运行数据。

`tests/test_connector.py`：控制器、协议与 HTTP 行为测试；`tests/ui_smoke.py`：真实浏览器操作的模拟联调；`scripts/build.py`：目标平台独立包及 Mac DMG。

## 状态与线程

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> qr: 开始连接
    qr --> binding: 手机确认授权
    binding --> ready: 限时验证码匹配
    ready --> running: 启动文字回声测试
    running --> reconnecting: 网络暂时失败
    reconnecting --> running: 拉取恢复
    running --> needs_auth: 授权确认失效
    qr --> error: 过期或额外验证
    binding --> error: 绑定超时
    running --> stopped: 停止
    stopped --> qr: 清除旧授权后重扫
```

所有 iLink 变更在一个工作线程中顺序执行。HTTP 线程只入命令队列或读取状态快照。避免同时 poll/send 修改同一份 session，也避免 contextlib.redirect_stdout 的输出被多个桥线程混合。进程单实例锁按 live/demo 独立。不同机器/远端 Muse 环境不能共享这个本机锁，所以部署 Muse 前须停止桌面测试；不允许多个消费者使用同一机器人会话。

## 投递语义

1. 上游 poll 返回消息与 commit 块，不先推进游标。
2. SQLite 事务写入主人消息，唯一键是 message_id 与同条消息内的 item 次序。批次重放不重复入队。
3. 事务提交之后才提交上游去重 ID 和游标。commit 崩溃后可重拉，已落盘的消息不会因游标推进而被跳过。
4. 发送前把记录改为 sending，再使用稳定的上游 --key 语义提交；上游内部网络重试复用同一个 client_id。
5. 成功只记录 submitted，未知结果记 unconfirmed。若进程在发送窗口崩溃，重启不自动重发 sending 项。它可能尚未发送，也可能已送达；需要人工核实。**因此本机 MVP 不承诺 exactly-once，也不承诺每条队列消息都会自动重试直到送达。**

SQLite 保留原始测试文字/context_token，文件目录权限 0700、进程 umask 077，默认位于非同步应用数据目录。没有云端遥测，没有自动公开日志。数据库和上游引用缓存尚未提供自动轮换或加密，正式发行前应加可视化清理和操作系统密钥存储。界面只显示本次进程计数，不展示完整聊天历史。

## 授权细节

主人验证码为 32 位随机值（8 个十六进制字符），在本机页面显示，10 分钟有效，编码成 UTF-8 bytes 后用 constant-time 比较。消息必须带真实入站 user_id 和 context_token。既有主人不会被“重新绑定”静默覆盖；清除旧授权需要用户点击重新授权并确认。未知发信人无权让 AI 修改白名单。

独立包不持有 Muse 或微信客户端的私有 token；iLink bot_token 仅由用户扫码确认后取得。未实现平台额外验证时给出明确错误，不能通过伪造确认响应、复用其他账号凭证或忽略验证字段继续。

## 打包

在目标系统安装 requirements-build.txt，运行 scripts/build.py。Mac 内含 Python，不依赖系统 Python。仅文字运行包不包含 cryptography；媒体处理被外层禁用。上游全量媒体回归测试可另外安装 cryptography>=41，但不以此开放 GUI 媒体功能。

打包先在系统临时目录生成 .app，避免同步文件提供者给 Python.framework 写入 Finder 信息导致签名失败；对自建应用作 ad-hoc 签名并验证，再输出 .app 与 ZIP。--dmg 添加标准 Applications 拖拽安装入口。无 Apple Developer ID 与公证时不能称为正式免提示安装包。Windows/Linux 打包分支尚未实测。

## 接下来优先做什么

- 获得真实 Muse Hook 部署环境与注册方式，建立可核实的安装/心跳/worker 收发反馈；只有手机确认后的真实测试才显示 Muse 已连接。
- 用符合条件的微信账号验收 QR、额外验证、错误码、动态 baseurl、断网与 token 生命周期；对照腾讯新版变化新增固定 fixture。
- Developer ID 签名、公证、安装/退出错误对话框、密钥链、自动轮换与可视化清理。之后再考虑受限主动提醒与媒体。
- 不让来自微信的文本安装代码、自动更新组件或扩大权限；不增加主号好友聊天的逆向接管。
