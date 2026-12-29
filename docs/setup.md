# Connect your own activity

[Home](../README.md) · [简体中文](zh-CN/setup.md) · [Data and privacy](privacy.md) · [Reading the charts](metrics.md)

For a preview without collecting anything, [run the demo](../README.md#try-the-demo). For live data, choose **one** way to launch the dashboard. By default both use port 8765.

## Desktop builds

Download the [latest release](https://github.com/zhanghan02/aw-agent-focus/releases/latest). Choose the Windows x64 `.exe` or the macOS Apple Silicon `.dmg`. These builds are unsigned. Windows SmartScreen or macOS may show a warning. On macOS, allow ActivityWatch under **System Settings → Privacy & Security → Accessibility** so it can read the foreground window.

The launcher starts the bundled ActivityWatch if necessary, starts the dashboard and opens your browser. It does not install agent hooks or start the Windows guard. For the goal concentration chart and calendar shown on the home page, use the source version if the release is v0.1.3.

## From source

Use Python 3.11+ and the [checkout from the demo](../README.md#try-the-demo). Run commands from the repository root. Substitute `python3` for `python` where needed.

1. Install and start [ActivityWatch](https://activitywatch.net/). Confirm its [local UI](http://127.0.0.1:5600/) shows recent window activity.
2. Stop the demo with **Ctrl+C**. Run `python server.py` without `--demo`.
3. Open [the dashboard](http://127.0.0.1:8765/). Check today's date and look for **Live**. You can already review foreground work without any agent integrations.

The dashboard reads ActivityWatch through its local API and can fall back to a read-only local SQLite database if available. New activity still needs a running watcher.

Add [aw-watcher-web](https://github.com/ActivityWatch/aw-watcher-web) to distinguish browser tabs by site. Without the extension the analyzer uses window titles. To catch short switches, `python setup_hooks.py configure-aw --poll-time 1 --start` sets a one-second window sampling interval and starts ActivityWatch if needed. Restart an already running watcher to apply a changed interval.

## Agent events

Run the following from a checkout you plan to keep. The installer updates **both** Claude Code and Codex settings and registers the absolute path to [agent_hook.py](../agent_hook.py).

```sh
python setup_hooks.py install-hooks
python setup_hooks.py status
```

The default targets are `~/.claude/settings.json` and `~/.codex/hooks.json` (or `$CODEX_HOME/hooks.json`). The installer backs up existing hook sections under the [data directory](privacy.md) before changing them. Review the paths with `status`. Registration alone does not verify delivery. Submit a new turn and check the **AI 执行** row for a marker.

To remove these handlers, run `python setup_hooks.py uninstall-hooks` **before moving the checkout**. Reinstall from the new location. The four root script paths remain the same for existing installations.

The dashboard also reads compatible T3 Code metadata automatically. Set `AW_FOCUS_T3_DB=off` in the dashboard process environment to disable that lookup.

## Windows guard

On a Windows 10/11 desktop, start the guard in a separate terminal with `python wechat_guard.py --run`. By default it watches WeChat, Telegram and Discord. Change the list with `--apps` or `AW_FOCUS_DISTRACTIONS`.

| Action | Result |
| --- | --- |
| **Esc** | Return to the previous window immediately. |
| **F9** after the four-second pause | Allow a quick visit. Returning within 90 seconds of leaving skips the prompt. |
| **F10** after the pause | Allow a work conversation for up to 15 minutes. Five continuous minutes away end the pass early. |
| No choice for eight seconds after the pause | Return to the previous window. |
| **25m 深水区锁** in the dashboard | Block switches to guarded apps for 25 minutes while the guard is running. |

Use `python wechat_guard.py --unlock` to clear the lock and `python wechat_guard.py --stop` to stop the guard. Keep the dashboard and guard on the same data directory. With a compatible T3 Code database, the guard can remind you about a completed or blocked turn after 18 seconds in a watched app. Use `--no-nudge` to disable reminders.

The synthetic demo models a **2.5-second** pause. The live guard defaults to **4 seconds** and accepts `--debounce-seconds`.

### Optional Windows startup

`python setup_hooks.py configure-aw --poll-time 1 --autostart --autostart-services --start` enables ActivityWatch, the dashboard and the guard at sign-in. It also sets the sampling interval and starts ActivityWatch if needed. The two companion services start at the next sign-in. To remove those startup entries, run `python setup_hooks.py configure-aw --poll-time 1 --no-autostart --no-autostart-services`. This leaves the one-second interval in place. Separate Startup shortcuts are independent.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No activity | Run `python setup_hooks.py status`. Look for a healthy ActivityWatch API and a window bucket. On macOS check Accessibility access. |
| No agent markers | Check hook registration, pending events and whether the agent has emitted a new event since setup. The hook can queue events when ActivityWatch is offline. |
| Port in use or the demo still appears | Close the other dashboard, or run `python server.py --port 8766` and open [127.0.0.1:8766](http://127.0.0.1:8766/). |
| Want to compare with the original analysis | Run `python server.py --original`. This skips the task databases and pauses their cleanup until normal operation resumes. |

[Environment variable examples](../.env.example) are a reference. Set them in the process environment. The scripts do not load a `.env` file automatically.
