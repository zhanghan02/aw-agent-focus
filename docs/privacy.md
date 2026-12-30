# Data and privacy

[Home](../README.md) · [简体中文](zh-CN/privacy.md) · [Setup](setup.md) · [Metrics](metrics.md)

For screenshots, bug reports or a first look, run `python server.py --demo`. The [generator](../aw_agent_focus/demo.py) produces seven days of fictional data. The demo keeps its focus lock in memory.

## Live inputs

| Source | What the dashboard uses |
| --- | --- |
| ActivityWatch | Foreground app, window title, timestamps, time away and, if available, browser events. Site and path information can help distinguish pages. The URL parser strips credentials, query strings and fragments. ActivityWatch keeps its own original records. |
| [Agent hooks](../agent_hook.py) | Agent, event, phase, time, project name, session or thread ID, prompt length and a filtered model name if provided. The hook sends these fields to local ActivityWatch and queues failed deliveries locally. It does not save the prompt body. |
| [T3 Code](../aw_agent_focus/integrations/t3_objectives.py) | The analyzer reads local session and project metadata, previous titles, branches, timestamps, models, run status and changed file paths. It matches files and turns by fingerprint and skips message, command and patch bodies. Set `AW_FOCUS_T3_DB=off` to disable the T3 lookup. |
| [Codex Desktop and DSH](../aw_agent_focus/integrations/desktop_rounds.py) | The dashboard queries local Codex thread and turn databases in read-only mode. It scans DeepSeek Harness session logs, skipping messages and tool calls. Only IDs, times, titles, models and status are used to supplement the local timeline. |
| [Claude Code and desktop Code](../aw_agent_focus/integrations/desktop_rounds.py) | Local logs supply client type, thread and turn IDs, timestamps, title, directory name, model and end status. The dashboard excludes tool results and subtasks and does not store prompt or reply text. |
| [Gemini CLI and Antigravity](../agent_hook.py) | Hook input can include conversation context. Only event metadata goes to local ActivityWatch. Backups next to the original Google client settings can contain private configuration. Keep them private. |
| [Windows guard](../wechat_guard.py) | Optional foreground switch and guard decisions. Reminders use local T3 Code run and permission metadata. |

The default dashboard uses the loopback interface and has no authentication. Keep it local. Window titles, work topics and exports may reveal private work even when no prompts are recorded.

## Storage and retention

The default directory is `~/.aw-agent-focus/`. Override it with `AW_FOCUS_DATA_DIR` or `--data-dir`. Use the same location for the server, hooks and guard. Keep it outside the checkout.

| Local file | Contents and lifetime |
| --- | --- |
| `tasks.sqlite3` | Project, task and daily summaries persist. Operation details are retained for today and the 89 preceding calendar days. |
| `text-context.sqlite3` | Optional title samples for the same 90-day window, plus cached model classifications. A title used as a task name may survive in summaries. |
| `week_cache.json` | Cached dashboard results for recent days. |
| `supervisor.log` | Windows supervisor starts, exits and retries, including timestamps, process IDs and exit codes. Files rotate at 256 KiB with one backup. |
| `annotations.json`, `domain_rules.json`, `task_reviews.json` | Legacy files are left intact. Automatic analysis ignores these files and old step corrections. Recalculating a previous day can change its classification and score. |
| `spool.jsonl`, `guard_events.jsonl`, `backups/` | Pending events, local guard history and backups of existing hook sections. Keep backups private, as other tools' hooks can contain sensitive commands. |

The 90-day cleanup applies to the specified detail records. It does not erase local exports, other logs or the source histories held by ActivityWatch and MineContext. Running with `--original` pauses task database cleanup.

## Optional title sampling and models

Both are off by default. In the data directory, create `text-settings.json` and restart the dashboard. Include only the fields you want. The following example enables Windows title sampling for one app and points to a model on the same machine. Replace `your-model` with a model your endpoint serves.

```json
{
  "apps": ["ChatGPT"],
  "base_url": "http://127.0.0.1:11434/v1",
  "model": "your-model",
  "comparison": false
}
```

- **Title sampling.** On Windows, [the helper](../aw_agent_focus/text/foreground.ps1) checks the allowlisted foreground process about every three seconds. It looks for one visible document name or selected tab name. It does not request a screenshot, document text or typed input. Titles are filtered but can still contain business information. Omit `apps` to disable sampling.
- **Model requests.** Set `base_url` and `model` or the environment variables `AW_TEXT_BASE_URL` and `AW_TEXT_MODEL`. Use `AW_TEXT_API_KEY` if required. A compatible Chat Completions endpoint receives fixed instructions and [allowlisted concepts](../aw_agent_focus/text/model.py) from titles, sometimes in pairs. These can reveal subject matter. Requests exclude raw titles, URLs, timestamps and session text. Use HTTPS for public endpoints. Local analysis continues if the model is unavailable.
- **MineContext comparison.** Setting `comparison` to `true` requires a separate compatible MineContext development bridge. That application may capture screenshots and call models according to its own settings. Comparison data goes to `comparison/tasks.sqlite3` and does not feed the main score. [Bridge implementation](../aw_agent_focus/integrations/minecontext.py)

Keep credentials, databases, connection files and real activity exports out of issues and pull requests.
