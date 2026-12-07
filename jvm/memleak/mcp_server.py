#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memleak MCP server —— 把内存泄漏采集/查询/报告包装成 MCP tools。

传输：stdio（newline-delimited JSON-RPC 2.0），纯 Python 标准库，无第三方依赖。

暴露的工具：
  memleak_start    启动一次后台采集（k8s 自动跟随时用 pod_selector）
  memleak_status   查询某个 job 的进度
  memleak_report   取采集完成后 report.md 内容
  memleak_analyze  对已有输出目录重新分析（不重新采集）

在 OpenCode / 兼容 MCP 的客户端里配置（示例见文件末尾注释），AI 即可直接调用。
"""

import sys
import os
import json
import time
import uuid
import subprocess

DIR = os.path.dirname(os.path.abspath(__file__))
MEMLEAK = os.path.join(DIR, "memleak.py")
JOBS_DIR = os.path.join(DIR, "jobs")
os.makedirs(JOBS_DIR, exist_ok=True)


TOOLS = [
    {
        "name": "memleak_start",
        "description": (
            "启动 JVM 内存泄漏采集（后台，小时级）。k8s 场景用 pod_selector（如 app=vgateway）"
            "可自动跟随发版；物理机用 provider=local + target=<java pid>。启动后用 memleak_status 查进度，"
            "memleak_report 取结论。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["k8s", "local"], "description": "执行通道"},
                "target": {"type": "string",
                           "description": "k8s: pod-selector(如 app=vgateway) 或 pod名；local: java pid"},
                "business_pkg": {"type": "string", "description": "业务包前缀，如 org.api / com.vfund"},
                "duration": {"type": "string", "description": "采集时长，如 8h / 30m / 600s"},
                "service": {"type": "string", "description": "服务名（写进报告抬头）"},
                "histo_interval": {"type": "string", "description": "对象快照间隔，默认 15m"},
                "ns": {"type": "string", "description": "k8s 命名空间，默认 kr-local"},
                "project": {"type": "string", "description": "源码仓库路径（报告里给 AI 归因用）"},
            },
            "required": ["provider", "target", "business_pkg", "duration"],
        },
    },
    {
        "name": "memleak_status",
        "description": "查询某个采集任务的进度（是否运行、已运行多久、快照数、报告是否生成）",
        "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
    },
    {
        "name": "memleak_report",
        "description": "获取采集完成后的 report.md 全文（趋势结论 + 嫌疑类 + 真假验证 + AI prompt）",
        "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
    },
    {
        "name": "memleak_analyze",
        "description": "对已有采集目录重新分析并生成报告（不重新采集），可用于剔除发版污染后的数据",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_dir": {"type": "string", "description": "采集输出目录"},
                "business_pkg": {"type": "string", "description": "业务包前缀"},
            },
            "required": ["out_dir", "business_pkg"],
        },
    },
]


# ---------------- job 持久化 ----------------

def _job_path(job_id):
    return os.path.join(JOBS_DIR, job_id + ".json")


def _save_job(job):
    with open(_job_path(job["job_id"]), "w") as f:
        json.dump(job, f, ensure_ascii=False)


def _load_job(job_id):
    p = _job_path(job_id)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _count_snapshots(out_dir):
    h = os.path.join(out_dir, "histo")
    if not os.path.isdir(h):
        return 0
    return len([f for f in os.listdir(h) if f.endswith(".tsv")])


def _probe_pid_k8s(pod, ns):
    p = subprocess.run(["kubectl", "exec", pod, "-n", ns, "--", "jps", "-l"],
                       capture_output=True, text=True, timeout=60)
    for line in (p.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and ".jar" in parts[1]:
            return int(parts[0])
    raise RuntimeError("无法探测 java PID（pod 内 jps 失败或镜像非完整 JDK）")


# ---------------- tools 实现 ----------------

def tool_start(args):
    provider = args["provider"]
    target = str(args["target"])
    pkg = args["business_pkg"]
    duration = args["duration"]
    service = args.get("service", "")
    histo = args.get("histo_interval", "15m")
    ns = args.get("ns", "kr-local")
    project = args.get("project", DIR)

    job_id = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    out = os.path.join(DIR, "reports", "mcp_" + job_id)
    os.makedirs(out, exist_ok=True)

    if provider == "k8s":
        if "=" in target:  # pod-selector → 自动跟随发版
            cmd = [sys.executable, MEMLEAK, "watch", "--provider", "k8s",
                   "--pod-selector", target, "--auto-pid", "--ns", ns]
        else:              # 固定 pod → 自动探测 pid
            pid = _probe_pid_k8s(target, ns)
            cmd = [sys.executable, MEMLEAK, "watch", "--provider", "k8s",
                   "--pod", target, "--pid", str(pid), "--ns", ns]
    else:
        cmd = [sys.executable, MEMLEAK, "watch", "--provider", "local", "--pid", target]

    cmd += ["--business-pkg", pkg, "--duration", duration, "--histo-interval", histo,
            "--service", service, "--out", out, "--project", project]

    log_path = os.path.join(out, "mcp_run.log")
    logf = open(log_path, "w")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)

    job = {"job_id": job_id, "pid": proc.pid, "out": out, "start_ts": time.time(),
           "status": "running", "cmd": cmd}
    _save_job(job)
    return ("已启动采集\n  job_id = %s\n  pid    = %d\n  输出目录 = %s\n"
            "  时长 = %s，业务包 = %s，镜像/目标 = %s\n"
            "用 memleak_status 查进度，memleak_report 取报告。"
            % (job_id, proc.pid, out, duration, pkg, target))


def tool_status(args):
    job = _load_job(args["job_id"])
    if not job:
        return "job 不存在：%s" % args["job_id"]
    alive = _alive(job["pid"])
    elapsed = time.time() - job["start_ts"]
    snaps = _count_snapshots(job["out"])
    report = os.path.exists(os.path.join(job["out"], "report.md"))
    return ("job=%s\n  进程=%s\n  已运行=%.1f 分钟\n  快照数=%d\n  报告=%s\n  目录=%s"
            % (job["job_id"], "运行中" if alive else "已结束", elapsed / 60.0, snaps,
               "已生成" if report else "未生成", job["out"]))


def tool_report(args):
    job = _load_job(args["job_id"])
    if not job:
        return "job 不存在：%s" % args["job_id"]
    rp = os.path.join(job["out"], "report.md")
    if not os.path.exists(rp):
        return "报告尚未生成（采集可能还在跑）。当前进度：\n" + tool_status(args)
    with open(rp) as f:
        return f.read()


def tool_analyze(args):
    out_dir = args["out_dir"]
    pkg = args["business_pkg"]
    csv_path = os.path.join(out_dir, "jstat.csv")
    histo_dir = os.path.join(out_dir, "histo")
    if not os.path.exists(csv_path) or not os.path.isdir(histo_dir):
        return "目录缺少 jstat.csv 或 histo/：%s" % out_dir
    # 复用 memleak 的分析+报告
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from analyzer import analyze\n"
        "from reporter import render_report\n"
        "a = analyze(%r, %r, %r, [%r], 20)\n"
        "render_report('re-analyze', %r, [%r], a, %r)\n"
        "print('level=', a['trend']['level'], 'suspects=', len(a['suspects']))\n"
    ) % (DIR, csv_path, histo_dir, os.path.join(out_dir, "after_gc.tsv"), pkg, DIR, pkg, out_dir)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    rp = os.path.join(out_dir, "report.md")
    if os.path.exists(rp):
        with open(rp) as f:
            return "重新分析完成。\n" + f.read()
    return "分析失败：\n" + (p.stderr or p.stdout)


def call_tool(name, args):
    if name == "memleak_start":
        return tool_start(args)
    if name == "memleak_status":
        return tool_status(args)
    if name == "memleak_report":
        return tool_report(args)
    if name == "memleak_analyze":
        return tool_analyze(args)
    raise RuntimeError("未知工具: %s" % name)


# ---------------- MCP stdio 主循环 ----------------

def _resp(rid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": rid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    return msg


def handle(req):
    method = req.get("method")
    rid = req.get("id")
    if method == "initialize":
        return _resp(rid, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "memleak", "version": "0.1"},
        })
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "tools/list":
        return _resp(rid, {"tools": TOOLS})
    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
            return _resp(rid, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:
            return _resp(rid, {"content": [{"type": "text", "text": "错误: %s" % e}], "isError": True})
    # 其他通知/请求
    if rid is None:
        return None
    return _resp(rid, error={"code": -32601, "message": "method not found: %s" % method})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = handle(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

# ---------------------------------------------------------------------------
# 在 OpenCode 里配置（opencode.json / 项目配置）示例：
#
# {
#   "mcp": {
#     "memleak": {
#       "type": "local",
#       "command": ["python3", "/Users/zhangling/IdeaProjects/vfund/docker/jvm/memleak/mcp_server.py"],
#       "enabled": true
#     }
#   }
# }
#
# 配置后 AI 可直接调用：memleak_start / memleak_status / memleak_report / memleak_analyze。
# ---------------------------------------------------------------------------
