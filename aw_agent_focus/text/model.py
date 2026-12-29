"""Batch classification of public vocabulary only. No captions, hosts or IDs leave the PC."""

import http.client
import ipaddress
import json
import os
import queue
import re
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit

from aw_agent_focus.analyzer import fingerprint
from aw_agent_focus.tasks.task_book import CHAT, SECRET
from aw_agent_focus.text.context import PRIVATE

# Bilingual work concepts. Only dictionary literals enter a request.
WORDS = """3d 2d scada cad dashboard heatmap demo example interactive visualisation visualization
digital twin sensor simulation workflow data process mining industry automation factory
production scheduling planning logistics fulfilment warehouse canvas chart graph webgl animation
interface prototype design typography layout component gallery css frontend web documentation
tutorial guide reference docs library api sdk developer package plugin framework github repository
debug error issue release pull request review performance benchmark test query database report
research paper article model inference training embedding llm ai agent context task project
subscription account billing budget cost plan monitoring incident outage configuration server
cloud deployment integration build security analytics time tracking productivity
三维 二维 工业 数字孪生 交互 可视化 演示 示例 原型 前端 设计 组件 图表 数据 生产 排程 模拟
调研 论文 文档 指南 教程 开发 接口 参考 案例 项目 模型 推理 向量 部署 测试 分析 诊断 订阅
报错 监控 运维 排查 故障 版本 代码 仓库 报表 统计 效率 时间 注意力 追踪 账号 管理 限流 恢复 配置 审核 工作流 验证 发布 支付 订单 预算 运单 采购 进度 资源 数据库 查询 系统 服务 页面 接入 对比 需求 能力 评审 交付 历史 仿真""".split()
LABELS = [
    "未知",
    "浏览可视化与交互案例",
    "查阅开发文档",
    "调研开源工具",
    "查阅研究资料",
    "排查系统故障",
    "分析统计报表",
    "查阅模型资料",
    "查阅部署与配置资料",
    "查看代码变更",
]
INSTRUCTION = (
    "以下各行是独立网页的脱敏术语，按语义选择最符合页面内容的一个编号。"
    "不要推测访问动机。工业仿真、三维和交互演示属于可视化案例。证据不足选0。"
    '只输出JSON整数数组，顺序和长度与输入相同。例如输入 [["demo","3d"],["api"]] 时输出 [1,0]。禁止代码块。'
    + " ".join(f"{i}={name}" for i, name in enumerate(LABELS))
)


PAIR = (
    "输入为短时间反复往返的两个窗口的术语。|左边为明确任务，右边为中间短暂操作的工具页或参考资料。"
    "根据工具用途、任务所需的操作和往返关系，判断是否很可能在配合完成同一件事。"
    "工作目标与工具用途直接相关选1，可以是不同的动作或词汇。无关或无法判断选0。"
    "只输出JSON整数数组，顺序和长度与输入相同，不输出解释或代码块。"
)


def concepts(text):
    if CHAT.search(text) or SECRET.search(text) or PRIVATE.search(text):
        return ()
    words = set(re.findall("[a-z]+|[23]d", text.casefold()))
    return tuple(
        word for word in WORDS if word in words or (not word.isascii() and word in text)
    )[:12]


def local_key(cfg):
    if os.environ.get("AW_TEXT_API_KEY"):
        return os.environ["AW_TEXT_API_KEY"]
    if os.name != "nt" or not cfg.get("dpapi_key"):
        return ""
    return (
        subprocess.check_output(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$s=ConvertTo-SecureString $env:AW_PROTECTED; "
                "[Net.NetworkCredential]::new('', $s).Password",
            ],
            env=dict(
                {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"},
                AW_PROTECTED=cfg["dpapi_key"],
            ),
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        .decode()
        .strip()
    )


def classify(url, model, key, batch):
    u = urlsplit(url)
    if u.username or u.password or u.query or u.fragment or not u.hostname:
        raise ValueError("invalid endpoint")
    if u.scheme == "http":
        if (
            u.hostname != "localhost"
            and not ipaddress.ip_address(u.hostname).is_private
        ):
            raise ValueError("HTTPS required")
        client = http.client.HTTPConnection
    elif u.scheme == "https":
        client = http.client.HTTPSConnection
    else:
        raise ValueError("unsupported protocol")
    paired = "|" in batch[0]
    if not all(
        row
        and row.count("|") == int(paired)
        and all(w in WORDS or w == "|" for w in row)
        for row in batch
    ):
        raise ValueError("outside vocabulary")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    body = dict(
        model=model,
        temperature=0,
        max_tokens=256,
        messages=[
            dict(role="system", content=PAIR if paired else INSTRUCTION),
            dict(role="user", content=json.dumps(batch, ensure_ascii=False)),
        ],
    )
    if "qwen" in model.casefold():
        body["chat_template_kwargs"] = {"enable_thinking": False}
    conn = client(u.hostname, u.port, timeout=15)
    try:
        conn.request(
            "POST",
            u.path.rstrip("/") + "/chat/completions",
            json.dumps(body).encode(),
            headers,
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("model unavailable")
        data = json.loads(response.read(32768))
        result = data["choices"][0]["message"]["content"]
        if not isinstance(result, str):
            raise ValueError("missing content")
        result = result.strip()
        values = json.loads(
            result.removeprefix("```json")
            .removeprefix("```")
            .removesuffix("```")
            .strip()
        )
        if (
            not isinstance(values, list)
            or len(values) != len(batch)
            or any(
                type(x) is not int or not 0 <= x < (2 if paired else len(LABELS))
                for x in values
            )
        ):
            raise ValueError("invalid classifications")
        return values
    finally:
        conn.close()


class TextModel:
    def __init__(self, path, cfg):
        self.url = os.getenv("AW_TEXT_BASE_URL") or cfg.get("base_url")
        self.model = os.getenv("AW_TEXT_MODEL") or cfg.get("model")
        self.since = cfg.get("model_from", "")
        self.pending = set()
        self.inputs = queue.Queue(maxsize=160)
        self.answers = {}
        self.generation = 0
        self.retry = 0
        self.lock = threading.Lock()
        self.status = "未开启"
        if self.url and self.model:
            self.status = "就绪"
            self.version = fingerprint(self.url + self.model + INSTRUCTION)
            with sqlite3.connect(path) as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS labels(key TEXT PRIMARY KEY, n INTEGER, seen REAL)"
                )
                db.execute(
                    "DELETE FROM labels WHERE seen<?", (time.time() - 89 * 86400,)
                )
                self.answers.update(db.execute("SELECT key,n FROM labels"))
                self.generation = len(self.answers)
            threading.Thread(target=self.worker, args=(path, cfg), daemon=True).start()

    def predict(self, words, day):
        if not self.model or not self.url or day < self.since or not words:
            return None
        key = fingerprint(
            self.version + (PAIR if "|" in words else "") + " ".join(words)
        )
        with self.lock:
            if key in self.answers:
                return self.answers[key]
            if (
                key not in self.pending
                and time.monotonic() > self.retry
                and not self.inputs.full()
            ):
                self.pending.add(key)
                self.inputs.put_nowait((key, words))
        return None

    def worker(self, path, cfg):
        key = None
        while True:
            items = [self.inputs.get()]
            time.sleep(0.25)
            while len(items) < 10 and not self.inputs.empty():
                items.append(self.inputs.get_nowait())
            try:
                if time.monotonic() < self.retry:
                    continue
                if key is None:
                    key = local_key(cfg if self.url == cfg.get("base_url") else {})
                values = [0] * len(items)
                for pair in (False, True):
                    indices = [
                        i for i, (_, w) in enumerate(items) if ("|" in w) == pair
                    ]
                    if indices:
                        answers = classify(
                            self.url, self.model, key, [items[i][1] for i in indices]
                        )
                        for i, n in zip(indices, answers):
                            values[i] = n
                with sqlite3.connect(path) as db:
                    db.executemany(
                        "INSERT OR REPLACE INTO labels VALUES(?,?,?)",
                        [(k, n, time.time()) for (k, _), n in zip(items, values)],
                    )
                with self.lock:
                    self.answers.update((k, n) for (k, _), n in zip(items, values))
                    self.generation = len(self.answers)
                    self.status = "已连接"
            except (
                OSError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                sqlite3.Error,
                subprocess.SubprocessError,
                http.client.HTTPException,
            ):
                self.status = "暂不可用，使用本机规则"
                self.retry = time.monotonic() + 60
            finally:
                with self.lock:
                    for k, _ in items:
                        self.pending.discard(k)
                        self.inputs.task_done()
