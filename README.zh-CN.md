<h1 align="center">AW Agent Focus</h1>

<p align="center">
  <strong>等 Claude Code 或 Codex 回复时，你切去了哪里？<br>它回复后，你多久才回到工作窗口？</strong>
</p>

<p align="center">
  把 ActivityWatch 的前台窗口记录和 AI 编程助手的提交、完成、权限请求放在同一条时间轴上，在本机复盘一天的工作。
</p>

<p align="center">
  <a href="https://github.com/zhanghan02/aw-agent-focus/actions/workflows/ci.yml"><img src="https://github.com/zhanghan02/aw-agent-focus/actions/workflows/ci.yml/badge.svg?branch=main" alt="主分支测试"></a>
  <a href="https://github.com/zhanghan02/aw-agent-focus/releases/latest"><img src="https://img.shields.io/github/v/release/zhanghan02/aw-agent-focus?color=147D76" alt="最新版本"></a>
  <a href="#先跑演示"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB" alt="Python 3.11 及以上"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-526174" alt="MIT 许可证"></a>
</p>

<p align="center">
  <a href="README.md">English</a> &nbsp; · &nbsp;
  <a href="#先跑演示">先跑演示</a> &nbsp; · &nbsp;
  <a href="https://github.com/zhanghan02/aw-agent-focus/releases/latest">下载安装包</a> &nbsp; · &nbsp;
  <a href="docs/zh-CN/setup.md">接入本机</a> &nbsp; · &nbsp;
  <a href="docs/zh-CN/privacy.md">数据与隐私</a>
</p>

![演示中的 15 次切换，左侧是编程工具和浏览器，右侧是聊天、社交和视频应用](docs/images/switches.png)

*演示中的一天，15 次疑似干扰里，有 8 次切到了微信。在看板上点播放，可以逐次回看从哪里切走。*

## 先跑演示

只需 **Python 3.11 或更高版本**。七天数据全部由程序模拟，无需安装第三方 Python 包、ActivityWatch 或配置任何 AI 工具。

```sh
git clone https://github.com/zhanghan02/aw-agent-focus.git
cd aw-agent-focus
python server.py --demo
```

如果系统使用 `python3`，替换最后一行的 `python` 即可。打开 [127.0.0.1:8765](http://127.0.0.1:8765/)，在「夜渡」点 **▶** 回放。按 **Ctrl+C** 停止服务。

## 换了两次窗口，还是在做同一件事

演示当天 **15:00**，开发者开始对比检索结果。接下来 **50 分钟**里，前台窗口切换了两次，工作目标一次也没变。Agent 同时在后台运行，这段时间只算一份人的投入。

![全天工作轨迹，按目标归组的前台活动和 14 个 AI 回合在时间上对齐](docs/images/timeline.png)

- **找一段完整的专注时间。** 点「最长专注」跳到这 50 分钟，再切换「目标切换」和「窗口切换」对照。点「查看构成」能看到每个子任务用了多久。
- **看一次回复后的等待。** 在「Agent 返回延迟归因」找到 **11:07:08**。Claude 请求权限时，前台是微信。**8 秒**后，工作窗口重新出现。
- **复盘一天。** 在「工作复盘」查看主要任务、反复打开的应用，以及等待 Agent 时发生的中断。[查看统计口径](docs/zh-CN/metrics.md)

## 接上自己的工作环境

| 使用方式 | 需要做什么 |
| --- | --- |
| [Windows x64 或 macOS Apple Silicon 安装包](https://github.com/zhanghan02/aw-agent-focus/releases/latest) | 内含 ActivityWatch，启动后在浏览器中打开看板。安装包尚未签名。 |
| [从源码运行](docs/zh-CN/setup.md) | Windows、macOS、Linux 均可。先启动 [ActivityWatch](https://activitywatch.net/)，再运行 `python server.py`。 |
| [接入 Claude Code 和 Codex](docs/zh-CN/setup.md#接入编程助手) | 用 Hooks 标记提交、完成和等待权限的时刻。看板也能自动读取兼容的本机 T3 Code 记录。 |
| [打开聊天前停一下](docs/zh-CN/setup.md#windows-切换防护) | Windows 可选防护默认停留 4 秒，可立即返回，也可选择工作沟通放行。 |

**版本说明** · 截图来自 `main` 分支。[v0.1.3 安装包](https://github.com/zhanghan02/aw-agent-focus/releases/tag/v0.1.3) 发布早于目标集中度曲线和日历热力图。想体验图中的界面，请运行源码版。

## 哪些数据会留下

默认在本机分析。Hooks 会记录提示词长度、项目名和会话标识等信息，不保存提示词正文。窗口标题和本地报告仍可能包含敏感信息。看板没有登录验证，请保留 `127.0.0.1` 监听地址。[查看保存期限、可选模型与 MineContext 对照](docs/zh-CN/privacy.md)

[代码结构与参与开发](CONTRIBUTING.md) · [反馈问题](https://github.com/zhanghan02/aw-agent-focus/issues) · [MIT 许可证](LICENSE)
