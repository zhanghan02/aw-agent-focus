# Reading the dashboard

[Home](../README.md) · [简体中文](zh-CN/metrics.md) · [Setup](setup.md) · [Privacy](privacy.md)

The dashboard measures observable foreground activity. It cannot tell whether a chat message was urgent, how quickly you regained your train of thought, or how much work you shipped. The [demo](../aw_agent_focus/demo.py) is a scripted scenario, so its seven-day trend is illustrative.

## Switches, tasks and focus

| Dashboard label | How to read it |
| --- | --- |
| 夜渡 · Switch map | Each trail links the previous app to a possible distraction. Press play to replay the day's switches. Use **流向明细** for details. |
| 窗口切换 · Window switches | Changes in the foreground window or page. The analyzer can collapse brief transitions through the system tray or a blank tab. |
| 目标切换 · Goal changes | A change in the inferred objective. Editing a file and viewing its preview can stay under one goal. Shared workspace or frequent switching alone is insufficient. |
| 目标集中度 · Goal concentration | The share of active foreground time spent on the leading goal over the preceding four minutes. Gaps indicate missing records or under two minutes of samples. |
| AI 执行 · Agent turns | Submissions, completions and permission requests aligned with foreground activity. An open triangle means the end time is unknown. Parallel turns never multiply human time. |

In **全天工作轨迹**, drag over a period to see its leading goal and share. That percentage covers the entire selection, while the line uses a rolling window. Use **查看构成** to inspect the supporting windows and subtasks. Press **Esc** to step back.

A focused block can span apps. A return within 15 seconds can continue a block, with up to 60 seconds away in total. Only foreground seconds on that goal count. Time away or a sampling gap over 15 seconds breaks continuity. A block reaches deep focus at **20 minutes**. The grouping can be wrong, especially for similar titles. Unidentified activity needs no follow-up. Select a foreground record and press **查看阶段** to see the time and attribution for that stage. Other activity during the interval is listed separately.

## Three different clocks

| Question | Measurement |
| --- | --- |
| Did I switch after a prompt? | The score uses the percentage of submissions followed by an eligible interruption within 60 seconds. The dashboard also computes a 15-second figure. |
| Did I switch while waiting? | The daily review pairs submissions with the end of a turn or a permission request. It cuts off at the first of that event and 60 seconds, and excludes waits with missing coverage or time away. |
| How long until I returned? | For eligible completions or requests while away from work, the dashboard looks up to 30 minutes ahead for the next work window. Screen-switch delays exclude time away from the keyboard. Offline discussions are reported separately. |

For example, a switch 40 seconds after submission can fall in the first measure even if the agent finished at second 12. A return to any recognized work window ends the third clock. It may belong to another project.

## Daily review and score

The daily review shows up to four topics with at least one minute of foreground time each. It checks ten-minute intervals for repeated brief visits to multiple AI sessions and shows interruptions per active hour. Its baseline is the median of eligible days in the previous seven calendar days. Each day needs at least 30 active minutes. The review needs three eligible prior days and 30 active minutes on the selected day to compare rates.

The [daily score](../aw_agent_focus/tasks/task_book.py) starts at 80. Deep focus minutes add up to 25 points. Interruptions, the 60-second rate and hours with overload warnings reduce the result. The displayed score is rounded and bounded to 0–100. Days without activity have no score.

[Event analysis](../aw_agent_focus/analyzer.py) · [Goal grouping](../aw_agent_focus/tasks/goal_windows.py) · [T3 Code matching](../aw_agent_focus/integrations/t3_objectives.py)
