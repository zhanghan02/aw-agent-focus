# AW Agent Focus

给并行开着多个 Coding Agent 的开发者用的注意力拓扑与微摩擦面板。基于 [ActivityWatch](https://github.com/ActivityWatch/activitywatch) 本地窗口事件与 Claude Code / Codex 生命周期 Hooks，看清你在 Agent 思考那十几秒空隙里是怎么失焦切去聊天软件的，并用 2.5 秒微摩擦遮罩把无意识手滑拦下来。

A local-first attention topology and micro-friction dashboard for developers orchestrating multiple AI coding agents, built on top of ActivityWatch and Claude Code / Codex lifecycle hooks. Zero third-party Python dependencies (`stdlib` only).

![演示模式截图：7日干预趋势、微逃避桑基流向图、全天心流光谱轴与多AI会话轮询拆解](docs/screenshot.png)

## 先看效果（无需安装 ActivityWatch）

需要 Python 3.11 以上，无需安装任何 `pip` 依赖：

```sh
git clone https://github.com/zhanghan02/aw-agent-focus.git
cd aw-agent-focus
python3 server.py --demo
```

浏览器打开 <http://127.0.0.1:8765/>。演示数据由 [`demo.py`](demo.py) 里的确定性公式合成，展示开启 2.5 秒微摩擦防抖前后 7 天的状态转移与心流变化。

## 接上自己的机器

1. 安装并启动 [ActivityWatch](https://activitywatch.net/)（默认监听 `http://127.0.0.1:5600`）。
2. （推荐）在常用浏览器安装官方 [ActivityWatch Web Watcher (`aw-watcher-web`)](https://github.com/ActivityWatch/aw-watcher-web) 扩展（支持 Chrome / Edge / Firefox / Brave），开启浏览器域名级精准归类与同站点翻页合并；未安装时自动回退到窗口标题规则。
3. 将窗口采样间隔调至 1 秒，并把生命周期打点脚本挂入本机 Claude Code（`~/.claude/settings.json`）与 Codex（`~/.codex/hooks.json`）：

   ```sh
   python3 setup_hooks.py configure-aw --poll-time 1 --autostart --start
   python3 setup_hooks.py install-hooks
   python3 setup_hooks.py status
   ```

4. 启动本地实时可视化面板：

   ```sh
   python3 server.py
   ```

   打开 <http://127.0.0.1:8765/> 即可查看本机实时数据（右上角显示 `Live 在线 · Web 域名` 表示已检测到网页扩展桶）；点击全天光谱轴上的任意片段可一键将其标记或取消为「线下讨论 / 会议」。可通过 `AW_FOCUS_WEB_WORK` 与 `AW_FOCUS_WEB_DISTRACTIONS` 环境变量自定义工作或干扰域名（逗号分隔）。

5. （可选，仅 Windows）积累基线后开启 2.5 秒微摩擦防抖遮罩：

   ```powershell
   python wechat_guard.py --run
   ```

   切向微信等目标应用时会在窗口上方覆盖 2.5 秒半透明倒计时层：按 `Esc` 立即最小化退回原开发窗口；等待倒计时结束或按 `Space` 则放行并开启滑动免打扰租约。

## 几个设计决定

- **看状态转移拓扑，不看粗粒度总时长。** 真正打碎多 Agent 开发心流的不是“今天聊了 40 分钟微信”，而是每 70 秒点开看 3 秒就关的微逃避循环，以及在同一面板里对 5 个 AI 会话每 8 秒切换一次的人肉轮询。面板重点计算 `前序应用 → 干扰源` 的桑基流向、`<15s` 短切占比与 AI 会话过载轮询标记。
- **窗口焦点与 `aw-watcher-web` 域名级时间轴融合。** 仅看窗口标题会把 `localhost` 联调页和技术博客误判成离开工作，也会把同一文档站内的连续点击翻页算成高频闪切。`analyzer.py` 以操作系统前台窗口为真源，在时间轴上叠加 `aw-watcher-web` 激活标签页域名（自动剥离 URL 中的 Query / Hash / 凭证并将内网地址归并为 `localhost` / `intranet`）：将同站点或同代码仓内的连续翻页合并为一段沉浸阅读，对多个网页版 AI 会话标签页之间的快速轮询保留过载告警，并把切向视频、社交与问答站点的行为按具体站点记入桑基图流向。
- **穿透任务栏、托盘与新标签页的瞬态点击。** 在 Windows 上从右下角系统托盘打开聊天软件或按 `Ctrl+T` 新开标签页输入网址时，焦点会先在 `explorer.exe` 或空白新标签页停留 0.1~3 秒。`analyzer.py` 自动穿透 `<5 秒` 的壳层与新标签页中转，把触发源准确归因到前序真实工作窗口，也不会误记为离开工作。
- **用原生 Agent Hooks 代替全局键盘钩子。** 不挂 `WH_KEYBOARD_LL` 低级键盘钩子（避免 Windows UIPI 管理员窗口盲区、输入掉帧与安全软件误报），也不截屏喂视觉模型。直接用 Claude Code / Codex 的 `UserPromptSubmit` 与 `Stop` 钩子记录精确时间戳，且**绝不保存 Prompt 原文或环境变量密钥**（仅记录字符长度与项目名）。
- **区分“线下同事打断”与“切屏分心”。** 纯屏幕探针看不到有人走到工位找你讨论业务，但这类时段通常表现为单一业务页面长停留或伴随交谈产生的键鼠静止（AFK）。分析器将其单列为「线下讨论 / 业务占线」，并支持在时间轴上一键人工标注，不混充失焦损耗。
- **防抖宽限期从“离开聊天窗口”开始滑动计时。** 如果从打开微信那一刻固定倒计时 90 秒，正常聊了 2 分钟后临时切去浏览器复制一段文字再切回来就会被遮罩误拦。`wechat_guard.py` 改为在已放行会话中持续续期，只有真正离开聊天窗口连续工作满 90 秒后才重新上锁。

## 已知限制

- 实时采集依赖本机已安装运行 ActivityWatch（支持 `127.0.0.1:5600` API 在线读取及本地 SQLite 只读回退）。
- `server.py` 与 `agent_hook.py` 跨平台可用（Windows / macOS / Linux）；`wechat_guard.py` 的置顶防抖遮罩调用 Win32 `SetWinEventHook` API，仅支持 Windows 10/11 桌面会话（macOS / Linux 尚未实现原生窗口遮罩）。
- 面板无身份认证，默认仅绑定 `127.0.0.1`，请勿直接暴露至公网。

## 测试

```sh
python3 -B tests/smoke.py
```

测试完全离线运行：校验 7 日演示数据生成、托盘点击穿透归因、线下讨论标注分流、滑动租约防抖状态机、Hook 隐私零原文落盘及 HTTP 服务各接口响应。

[MIT License](LICENSE)
