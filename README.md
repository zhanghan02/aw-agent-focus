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
3. 将窗口采样间隔调至 1 秒，并把生命周期打点脚本挂入本机 Claude Code（`~/.claude/settings.json`）与 Codex（`~/.codex/hooks.json`）（若本机使用 T3 Code，分析器也会自动只读读取其本地会话运行时间戳，零原文落盘）：

   ```sh
   python3 setup_hooks.py configure-aw --poll-time 1 --autostart --autostart-services --start
   python3 setup_hooks.py install-hooks
   python3 setup_hooks.py status
   ```

4. 启动本地实时可视化面板：

   ```sh
   python3 server.py
   ```

   打开 <http://127.0.0.1:8765/> 即可查看本机实时数据（右上角显示 `Live 在线 · Web 域名 · T3 探针` 表示已检测到网页扩展桶与 T3 Code 探针）：
   - 点击全天光谱轴上的任意片段可一键标记或取消「线下讨论 / 会议」；
   - 在左下角切换至 **`待归类/规则`** 标签页，可将任意未识别域名或桌面工具一键归类为 **工作 / 事务辅助（联调免罚） / 干扰** 并实时重算；
   - 点击顶部 **`🔒 25m 深水区锁`** 可一键开启 25 分钟深水区硬锁（期间切向聊天软件将自动拦截退回）。

5. （可选，仅 Windows）开启防脱敏微摩擦护盾与 Agent 完成闲置召回：

   ```powershell
   python wechat_guard.py --run
   ```

   切向微信等目标应用时会在窗口上方覆盖固定 4 秒半透明微摩擦遮罩：按 `Esc` 立即最小化并退回前序工作窗口；**冷却结束后不会自动放行**（8 秒未选自动收起退回），并排提供两档确认按钮：**`确认进入 · 90s (F9)`**（常规看一眼或简短回复，90 秒内往返免拦）与 **`💬 工作沟通 · 15m免拦 (F10)`**（适合边微信沟通工作边切浏览器查资料，15 分钟内跨窗口自由往返零弹窗；连续离开聊天软件满 5 分钟或满 15 分钟自动恢复防抖）。若后台 Agent 回合已完成或停在权限等待而你仍在聊天窗口停留超过 18 秒，右上角会自动弹出置顶轻提示一键切回。

## 几个设计决定

- **看状态转移拓扑，不看粗粒度总时长。** 真正打碎多 Agent 开发心流的不是“今天聊了 40 分钟微信”，而是每 70 秒点开看 3 秒就关的微逃避循环，以及在同一面板里对 5 个 AI 会话每 8 秒切换一次的人肉轮询。面板重点计算 `前序应用 → 干扰源` 的桑基流向、`<15s` 短切占比与 AI 会话过载轮询标记。
- **窗口焦点与 `aw-watcher-web` 域名级时间轴融合。** 仅看窗口标题会把 `localhost` 联调页和技术博客误判成离开工作，也会把同一文档站内的连续点击翻页算成高频闪切。`analyzer.py` 以操作系统前台窗口为真源，在时间轴上叠加 `aw-watcher-web` 激活标签页域名（自动剥离 URL 中的 Query / Hash / 凭证并将内网地址归并为 `localhost` / `intranet`）：将同站点或同代码仓内的连续翻页合并为一段沉浸阅读，对多个网页版 AI 会话标签页之间的快速轮询保留过载告警，并把切向视频、社交与问答站点的行为按具体站点记入桑基图流向。
- **穿透任务栏、托盘与新标签页的瞬态点击。** 在 Windows 上从右下角系统托盘打开聊天软件或按 `Ctrl+T` 新开标签页输入网址时，焦点会先在 `explorer.exe` 或空白新标签页停留 0.1~3 秒。`analyzer.py` 自动穿透 `<5 秒` 的壳层与新标签页中转，把触发源准确归因到前序真实工作窗口，也不会误记为离开工作。
- **用原生 Agent Hooks 代替全局键盘钩子。** 不挂 `WH_KEYBOARD_LL` 低级键盘钩子（避免 Windows UIPI 管理员窗口盲区、输入掉帧与安全软件误报），也不截屏喂视觉模型。直接用 Claude Code / Codex 的 `UserPromptSubmit` 与 `Stop` 钩子记录精确时间戳，且**绝不保存 Prompt 原文或环境变量密钥**（仅记录字符长度与项目名）。
- **区分“线下同事打断”与“切屏分心”。** 纯屏幕探针看不到有人走到工位找你讨论业务，但这类时段通常表现为单一业务页面长停留或伴随交谈产生的键鼠静止（AFK）。分析器将其单列为「线下讨论 / 业务占线」，并支持在时间轴上一键人工标注，不混充失焦损耗。
- **区分“跨窗口事务联调”与“无序高频闪切”，并为深度阅读提供微查词软容错。** 开发者在工作流与接码/翻译/代理等辅助工具之间往返复制粘贴时，分析器将其识别为靛蓝色的 `事务联调（Co-work）` 而非过载闪切；在连续 20 分钟深度阅读或编码中穿插不超过 2 次 `≤15 秒` 的词典/翻译查询或 `≤4 秒` 的护盾 `Esc` 秒退，软容错算法会将其平滑拼接为完整的 `≥20m 深水区`。
- **防脱敏微摩擦：固定 4 秒冷却 + 主动双档确认（90s 常规 / 15m 工作沟通通行证）。** 单纯倒计时自动放行会产生“发呆干等自动进聊天软件”的肌肉适应，而无差别阶梯加秒又会惩罚“边微信聊工作边切网页查资料”的正常协作。`wechat_guard.py` 采用固定 4 秒冷却 + 主动确认：日常看一眼点 `F9` 给 90 秒短免检；确认要谈工作点 `F10` 开启 15 分钟跨网页往返通行证（连续离开聊天窗口专注干活满 5 分钟即自动提前收口）。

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
