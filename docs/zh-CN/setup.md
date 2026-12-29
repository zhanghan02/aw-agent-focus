# 接入本机活动

[中文首页](../../README.zh-CN.md) · [English](../setup.md) · [数据与隐私](privacy.md) · [看懂图表](metrics.md)

只想看效果可以[先跑演示](../../README.zh-CN.md#先跑演示)。要用真实数据，安装包和源码版选一种即可。两个版本默认都使用 8765 端口。

## 桌面安装包

到 [GitHub Releases](https://github.com/zhanghan02/aw-agent-focus/releases/latest) 下载 Windows x64 的 `.exe` 或 macOS Apple Silicon 的 `.dmg`。构建尚未签名，Windows SmartScreen 或 macOS 可能提示风险。macOS 还需要在「系统设置 → 隐私与安全性 → 辅助功能」允许 ActivityWatch 读取前台窗口。

启动器会在需要时启动内置的 ActivityWatch，再启动看板并打开浏览器。它不会安装编程助手的 Hooks，也不会启动 Windows 切换防护。v0.1.3 还没有首页截图里的目标集中度曲线和日历热力图，想用这两项可直接运行源码。

## 从源码启动

准备 Python 3.11 及以上版本，按[首页步骤](../../README.zh-CN.md#先跑演示)把代码下载到本地。下文命令都在仓库根目录执行，使用 `python3` 的系统请替换命令中的 `python`。

1. 安装并启动 [ActivityWatch](https://activitywatch.net/)，在[本机 ActivityWatch 页面](http://127.0.0.1:5600/)确认能看到近期窗口记录。
2. 如果还在运行演示，按 **Ctrl+C** 停止。执行 `python server.py`，去掉 `--demo`。
3. 打开[本地看板](http://127.0.0.1:8765/)，查看右上角的 **Live** 状态和当天的前台活动。此时已经能自动归类和计算专注时间。

看板优先读取 ActivityWatch 本机接口。接口不可用时，会尝试只读访问本地 SQLite 数据库。要继续记录新活动，仍需运行采集器。

需要区分浏览器里的不同站点时，可安装 [aw-watcher-web 扩展](https://github.com/ActivityWatch/aw-watcher-web)。未安装时使用窗口标题。想记录快速切换，可执行 `python setup_hooks.py configure-aw --poll-time 1 --start`，把采样间隔设为 1 秒，并在需要时启动 ActivityWatch。已经运行的采集器需重启才能应用新间隔。

## 接入编程助手

在打算长期保留的仓库目录下运行以下命令。安装脚本会**同时修改 Claude Code 和 Codex 的配置**，登记 [agent_hook.py](../../agent_hook.py) 的绝对路径。

```sh
python setup_hooks.py install-hooks
python setup_hooks.py status
```

默认写入 `~/.claude/settings.json` 和 `~/.codex/hooks.json`。设过 `CODEX_HOME` 时会使用该目录下的 `hooks.json`。修改已有配置前，脚本会把原 Hooks 部分备份到[数据目录](privacy.md)的 `backups/`。用 `status` 核对注册路径后，再提交一次新任务，在「AI 执行」一行确认有新标记。

要移除本项目的 Hooks，运行 `python setup_hooks.py uninstall-hooks`。如果要移动整个仓库，先在旧目录卸载，到新目录后再安装。正常更新代码时，四个根目录脚本的路径保持不变。

看板还会自动读取兼容的 T3 Code 本机元数据。在启动看板前把环境变量 `AW_FOCUS_T3_DB` 设为 `off`，可关闭这项读取。

## Windows 切换防护

在 Windows 10/11 桌面会话里，另开一个终端运行 `python wechat_guard.py --run`。默认目标包括微信、Telegram 和 Discord，可通过 `--apps` 或 `AW_FOCUS_DISTRACTIONS` 指定进程名。

| 操作 | 结果 |
| --- | --- |
| 按 **Esc** | 立即最小化目标窗口，返回前一个工作窗口。 |
| 等 4 秒后按 **F9** | 临时放行。离开聊天应用后，90 秒内返回免拦。 |
| 等 4 秒后按 **F10** | 进入工作沟通模式，最多 15 分钟。连续离开聊天应用满 5 分钟会提前结束。 |
| 等待结束后 8 秒内未选择 | 自动收起并返回，不会直接放行。 |
| 在看板点「25m 深水区锁」 | 防护运行期间，25 分钟内切到目标应用会被退回。 |

执行 `python wechat_guard.py --unlock` 解除锁定，执行 `python wechat_guard.py --stop` 停止防护。看板和防护需要使用同一数据目录。有兼容的 T3 Code 记录时，在目标应用中停留满 18 秒后，如果有完成或等待授权的回合，可收到返回提醒。启动时加 `--no-nudge` 可以关闭提醒。

演示数据模拟的是 **2.5 秒**等待。真实防护默认 **4 秒**，可用 `--debounce-seconds` 调整。

### 可选的 Windows 开机启动

执行 `python setup_hooks.py configure-aw --poll-time 1 --autostart --autostart-services --start`，会设置 1 秒采样并在需要时启动 ActivityWatch，同时把 ActivityWatch、看板和防护加入当前用户的登录启动项。看板和防护会在下次登录时启动。

执行 `python setup_hooks.py configure-aw --poll-time 1 --no-autostart --no-autostart-services` 取消脚本管理的启动项，采样间隔仍为 1 秒。单独创建的启动快捷方式不受影响。

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 看不到活动 | 运行 `python setup_hooks.py status`，查看 ActivityWatch API 和窗口采集记录。macOS 还需检查辅助功能权限。 |
| 没有 AI 标记 | 核对注册路径和待补传事件数，确认安装后有新回合。ActivityWatch 离线时事件可以暂存。 |
| 端口被占用或仍在显示演示 | 停止另一个看板，或运行 `python server.py --port 8766` 后打开 [127.0.0.1:8766](http://127.0.0.1:8766/)。 |
| 想暂时停用任务分析 | 运行 `python server.py --original`。此时不访问任务库，明细清理也会暂停，恢复正常启动后补做。 |

[环境变量示例](../../.env.example)供查阅。请在启动进程的环境中设置变量，脚本不会自动读取 `.env`。
