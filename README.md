<h1 align="center">AW Agent Focus</h1>

<p align="center">
  <strong>Where do you go while your coding agent runs?<br>How long does it take to get back?</strong>
</p>

<p align="center">
  After setup, the dashboard automatically tracks foreground activity and AI turns, groups tasks and prepares a daily review on your machine. Open it whenever you like. No logging, labeling or corrections required.
</p>

<p align="center">
  <a href="https://github.com/zhanghan02/aw-agent-focus/actions/workflows/ci.yml"><img src="https://github.com/zhanghan02/aw-agent-focus/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI on main"></a>
  <a href="https://github.com/zhanghan02/aw-agent-focus/releases/latest"><img src="https://img.shields.io/github/v/release/zhanghan02/aw-agent-focus?color=147D76" alt="Latest release"></a>
  <a href="#try-the-demo"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB" alt="Python 3.11 or newer"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-526174" alt="MIT license"></a>
</p>

<p align="center">
  <a href="README.zh-CN.md"><strong>简体中文</strong></a> &nbsp; · &nbsp;
  <a href="#try-the-demo">Try the demo</a> &nbsp; · &nbsp;
  <a href="https://github.com/zhanghan02/aw-agent-focus/releases/latest">Download</a> &nbsp; · &nbsp;
  <a href="docs/setup.md">Setup</a> &nbsp; · &nbsp;
  <a href="docs/privacy.md">Privacy</a>
</p>

![A replay of 15 switches from coding tools and browsers to chat, social media and video apps](docs/images/switches.png)

*One day in the demo. Of 15 switches to potential distractions, 8 went to WeChat. The dashboard UI is in Simplified Chinese.*

## Try the demo

Run seven days of synthetic activity with **Python 3.11+**. No pip packages, ActivityWatch installation, API key or agent configuration required.

```sh
git clone https://github.com/zhanghan02/aw-agent-focus.git
cd aw-agent-focus
python server.py --demo
```

Use `python3` if needed. Open [127.0.0.1:8765](http://127.0.0.1:8765/) and press **▶** on the switch map. Stop the server with **Ctrl+C**.

## Read one afternoon

At **15:00** in the demo, the developer starts comparing retrieval results. Over the next **50 minutes**, they switch windows twice and stay on the same goal. The agent runs for much of that time. Its background work adds no extra minutes to the developer's total.

![A day of foreground activity, grouped by goal and aligned with 14 agent turns](docs/images/timeline.png)

- **Find a stretch of focused work.** Select **最长专注** to jump to that 50-minute stretch. Compare **目标切换** (goal changes) with **窗口切换** (window switches).
- **Check a delayed return.** Under **Agent 返回延迟归因**, find **11:07:08**. Claude asked for permission while WeChat was in front. The next work window opened **8 seconds** later.
- **Review the day.** Scroll to **工作复盘** for recurring switches, time by topic and interruptions during agent waits. [How the metrics work](docs/metrics.md)

## Use your own activity

| Choose a starting point | What you get |
| --- | --- |
| [Windows x64 or macOS Apple Silicon](https://github.com/zhanghan02/aw-agent-focus/releases/latest) | Unsigned desktop builds bundle ActivityWatch and launch the dashboard in your browser. |
| [Run from source](docs/setup.md) on Windows, macOS or Linux | Start [ActivityWatch](https://activitywatch.net/), then run `python server.py`. This is the version shown above. |
| [Connect Claude Code or Codex](docs/setup.md#agent-events) | Add prompt, completion and permission events. Compatible T3 Code history is detected locally. |
| [Pause before opening chat](docs/setup.md#windows-guard) | The optional Windows guard gives you four seconds to go back, or you can choose a work chat pass. |

**Release note** · The screenshots show `main`. The [v0.1.3 installers](https://github.com/zhanghan02/aw-agent-focus/releases/tag/v0.1.3) predate the goal concentration chart and calendar heatmap.

## What stays on your machine

The default analysis runs locally. The agent hooks record prompt length, project and session metadata without saving prompt text. ActivityWatch window titles and local reports can still contain sensitive information. The dashboard has no sign-in, so keep it on `127.0.0.1`. [Data storage and optional model requests](docs/privacy.md)

[Contributing and code layout](CONTRIBUTING.md) · [Report a problem](https://github.com/zhanghan02/aw-agent-focus/issues) · [MIT license](LICENSE)
