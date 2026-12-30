# Contributing to AW Agent Focus

[English overview](README.md) · [中文首页](README.zh-CN.md) · [Data and privacy](docs/privacy.md)

Start with `python server.py --demo` and open [the dashboard](http://127.0.0.1:8765/). Python 3.11+ is enough. The demo uses synthetic data, so you can reproduce a switch or share a screenshot without exposing your activity history.

## Product goal

Once connected, collection, classification, scoring and daily review run without user input, even when the dashboard is closed. Inference can be wrong. Leave uncertain activity unidentified and keep inspection read-only. A score must never depend on filling out a queue, adding a note or correcting a task. The optional chat guard and focus lock are independent controls.

## Where to make a change

| Area | Start here |
| --- | --- |
| Dashboard HTTP API, cache and refresh | [server.py](server.py) |
| Window events, agent waits, daily review | [aw_agent_focus/analyzer.py](aw_agent_focus/analyzer.py) |
| Task attribution, goal grouping and retention | [aw_agent_focus/tasks/](aw_agent_focus/tasks/) |
| ActivityWatch discovery, T3 history and MineContext | [aw_agent_focus/integrations/](aw_agent_focus/integrations/) |
| Optional title capture and model requests | [aw_agent_focus/text/](aw_agent_focus/text/) |
| Seven days of synthetic activity | [aw_agent_focus/demo.py](aw_agent_focus/demo.py) |
| Dashboard layout, interactions and styles | [web/](web/) |
| Agent configuration and event delivery | [setup_hooks.py](setup_hooks.py) and [agent_hook.py](agent_hook.py) |
| Windows guard and focus lock | [wechat_guard.py](wechat_guard.py) |
| Desktop launcher, installers and bundled assets | [packaging/](packaging/) and [release workflow](.github/workflows/release.yml) |

The four root scripts are entry points. Existing agent configuration and Windows startup entries can refer to their absolute paths. Keep those paths working when moving internal modules.

## Verify a change

Run both suites from the repository root. Use `python3` if required by your system.

```sh
python -B -m unittest discover -s tests -p "*_test.py"
python -B tests/smoke.py
```

The [tests](tests/) cover task grouping, retention, optional integrations and local HTTP behavior. The smoke suite starts a temporary loopback server. Neither suite requires live ActivityWatch data. [CI](.github/workflows/ci.yml) runs on Windows, macOS and Linux with Python 3.11 and 3.13.

For a chart change, include the demo date, selected time range and expected display. For a calculation change, include a small synthetic example and the expected counts. Check that overlapping agent turns do not duplicate foreground time.

For a bug report, include your OS, release or commit, launch mode and steps to reproduce. Remove real window titles, session IDs, credentials and private paths. Please keep local databases, hook backups and real exports out of issues and patches.
