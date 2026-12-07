#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memleak watch —— JVM 内存泄漏自动采集 + 判定工具入口。

用法示例：
  本机数据面直连 + 采集 1 小时：
    python3 memleak.py watch --pid 12345 --duration 1h --service custody

  k8s 场景（进 pod 内执行 jstat/jcmd）：
    python3 memleak.py watch --pid 1 --provider k8s --pod custody-xxx --ns kr-local \\
        --duration 1h --service custody

  只想快速试跑 90 秒看效果：
    python3 memleak.py watch --pid 12345 --duration 90s --histo-interval 20s

流程：自检连 JVM → 后台挂 jstat 采曲线 + 定时抓对象快照 → 到点 GC 验证 → 分析 → 出报告。
详见同目录 README.md 与《JVM内存泄漏自动化采集工具设计方案.md》。
"""

import argparse
import os
import sys
import threading
import time

from collector import Runner, probe, capture_jstat, capture_histo, trigger_gc, find_java_pid, capture_mem
from analyzer import analyze, analyze_memory, load_mem
from reporter import render_report


def parse_duration(s):
    """解析时长，支持 30s / 10m / 24h / 2d 或纯数字（秒）。"""
    s = s.strip().lower()
    if s.replace(".", "").isdigit():
        return float(s)
    for unit, mult in (("s", 1), ("m", 60), ("h", 3600), ("d", 86400)):
        if s.endswith(unit):
            return float(s[:-1].strip()) * mult
    raise argparse.ArgumentTypeError("无法解析时长: %s（示例 30s / 10m / 24h / 2d）" % s)


def build_parser():
    p = argparse.ArgumentParser(prog="memleak", description="JVM 内存泄漏自动采集 + 判定")
    sub = p.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("watch", help="挂机采集并出报告")
    w.add_argument("--pid", type=int, default=None, help="目标 JVM 进程 ID（与 --auto-pid 二选一）")
    w.add_argument("--service", default="", help="服务名（写进报告抬头）")
    w.add_argument("--duration", default="1h", help="采集时长（如 90s/10m/24h），默认 1h")
    w.add_argument("--stat-interval", type=float, default=1.0, help="jstat 采样间隔（秒，默认 1）")
    w.add_argument("--histo-interval", default="15m", help="对象快照间隔（如 1m/15m/30m），默认 15m")
    w.add_argument("--histo-all", action="store_true",
                   help="采样用 -all（不触发 Full GC，适合高频；默认 live，判泄漏更准）")
    w.add_argument("--business-pkg", action="append", default=None,
                   help="业务包前缀，可多次指定（默认 com.vfund）")
    w.add_argument("--topn", type=int, default=20, help="嫌疑类 TOP N（默认 20）")
    w.add_argument("--out", default=None, help="输出目录（默认 ./reports/<时间戳>）")
    w.add_argument("--project", default=".", help="源码仓库路径（写进报告供 AI 用）")
    w.add_argument("--provider", choices=["local", "k8s"], default="local", help="执行通道")
    w.add_argument("--pod", default=None, help="k8s 通道的 pod 名（固定名，发版后需重跑）")
    w.add_argument("--pod-selector", default=None, help="k8s 通道的 pod label 选择器（如 app=vgateway，发版自动跟随）")
    w.add_argument("--auto-pid", action="store_true", help="配合 --pod-selector：用 jps 动态找 java PID（发版后 pid 变也不怕）")
    w.add_argument("--ns", default="kr-local", help="k8s 命名空间（默认 kr-local）")
    w.add_argument("--skip-gc", action="store_true", help="跳过结束时强制 Full GC 验证")
    return p


def _capture_histo_retry(runner, pid_getter, histo_path, all_objects, attempts=6, wait=10):
    """抓一张快照，失败重试（容忍发版切换窗口：6 次 * 10s ≈ 最长 1 分钟）。"""
    for i in range(attempts):
        try:
            capture_histo(runner, pid_getter(), histo_path, all_objects=all_objects)
            return True
        except Exception as e:
            print("[采集][重试 %d/%d] 快照失败：%s" % (i + 1, attempts, str(e)[:80]))
            time.sleep(wait)
    return False


def _append_mem(runner, pid_getter, csv_path):
    """采一次内存快照（堆/元空间/RSS/堆外）并追加到 mem.csv；失败不影响主流程。"""
    import csv as _csv
    try:
        m = capture_mem(runner, pid_getter())
    except Exception as e:
        print("[采集][警告] 内存快照失败：%s" % str(e)[:80])
        return
    exists = os.path.exists(csv_path) and os.path.getsize(csv_path) > 0
    with open(csv_path, "a", newline="") as f:
        w = _csv.writer(f)
        if not exists:
            w.writerow(["ts", "young_mb", "old_mb", "heap_mb", "metaspace_mb", "rss_mb", "offheap_mb"])
        w.writerow([round(time.time(), 1), m["young_mb"], m["old_mb"], m["heap_mb"],
                    m["metaspace_mb"], m["rss_mb"], m["offheap_mb"]])


def cmd_watch(args):
    runner = Runner(args.provider, args.pod, args.ns, pod_selector=args.pod_selector)

    # pid 策略：--auto-pid 每次动态 jps 探测；否则用固定 --pid
    if args.auto_pid:
        def pid_getter():
            return find_java_pid(runner)
    elif args.pid is not None:
        def pid_getter():
            return args.pid
    else:
        raise SystemExit("需指定 --pid，或用 --pod-selector + --auto-pid 动态探测 java PID")

    out = args.out or os.path.join("reports", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(os.path.join(out, "histo"), exist_ok=True)
    pkgs = args.business_pkg or ["com.vfund"]

    pid = pid_getter()
    print("[自检] 连接 pid=%d ..." % pid)
    ver = probe(runner, pid)
    print("[自检] 已连上：%s" % ver)
    print("[自检] 输出目录 %s；业务包过滤 %s；采集时长 %s" % (out, pkgs, args.duration))

    duration = parse_duration(args.duration)
    histo_interval = parse_duration(args.histo_interval)
    stat_ms = max(100, int(args.stat_interval * 1000))

    csv_path = os.path.join(out, "jstat.csv")
    mem_csv_path = os.path.join(out, "mem.csv")

    # jstat 曲线后台线程持续采（支持发版自动重连），主线程负责定时抓对象快照
    stop = threading.Event()
    t = threading.Thread(target=capture_jstat, args=(runner, pid_getter, stat_ms, csv_path, stop), daemon=True)
    t.start()

    start_mono = time.monotonic()
    next_histo = start_mono  # 立即先抓一张
    snap = 0
    try:
        while time.monotonic() - start_mono < duration:
            if time.monotonic() >= next_histo:
                histo_path = os.path.join(out, "histo", "%d.tsv" % int(time.time()))
                if _capture_histo_retry(runner, pid_getter, histo_path, args.histo_all):
                    snap += 1
                    print("[采集] 第 %d 张对象快照 -> %s" % (snap, os.path.basename(histo_path)))
                _append_mem(runner, pid_getter, mem_csv_path)
                next_histo += histo_interval
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[中断] 提前收尾 ...")
    finally:
        stop.set()
        t.join(timeout=15)

    if snap == 0:
        _capture_histo_retry(runner, pid_getter, os.path.join(out, "histo", "%d.tsv" % int(time.time())),
                             args.histo_all)
        snap += 1

    # 真假验证：强制一次 Full GC，再抓 live 快照对比
    after_gc_path = None
    if not args.skip_gc:
        try:
            ok, msg = trigger_gc(runner, pid_getter())
        except Exception as e:
            ok, msg = False, str(e)[:80]
        print("[验证] GC.run -> %s" % msg[:80])
        if ok:
            time.sleep(1.0)
            after_gc_path = os.path.join(out, "after_gc.tsv")
            try:
                capture_histo(runner, pid_getter(), after_gc_path, all_objects=False)
                print("[验证] 已抓 Full GC 后 live 快照 after_gc.tsv")
            except RuntimeError as e:
                print("[验证][警告] %s" % e)

    print("[分析] 计算趋势 / 嫌疑类 / 真假判定 / 内存总览 ...")
    analysis = analyze(csv_path, os.path.join(out, "histo"), after_gc_path, pkgs, args.topn)
    mem_analysis = analyze_memory(load_mem(mem_csv_path))
    render_report(args.service, args.project, pkgs, analysis, out, mem_analysis)

    print("[完成] 报告已生成：%s" % os.path.join(out, "report.md"))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "watch":
        return cmd_watch(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
