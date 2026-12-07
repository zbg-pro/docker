# -*- coding: utf-8 -*-
"""采集层：执行 jstat / jcmd，把原始数据落盘（只读观测，不改任何状态）。

落地文件（与《设计方案》第 2 节对应）：
  jstat -gcutil 持续输出         -> <out>/jstat.csv
  jcmd GC.class_histogram 快照  -> <out>/histo/<epoch>.tsv
  jcmd GC.run 之后的快照         -> <out>/after_gc.tsv

执行通道：local（本机直连）/ k8s（kubectl exec 进 pod）。

只读铁律：本模块只跑观测命令，绝不 kill / restart / 改 JVM 参数 / dump 堆。
"""

import csv
import subprocess
import time

# jstat -gcutil 输出的 13 列（顺序固定）
JSTAT_FIELDS = ["S0", "S1", "E", "O", "M", "CCS",
                "YGC", "YGCT", "FGC", "FGCT", "CGC", "CGCT", "GCT"]


class Runner:
    """命令执行通道：把目标 JVM 命令包成「本机直连」或「kubectl exec 进 pod」。

    k8s 通道指定 pod 有两种方式：
      1) pod=<固定名>：发版后 pod 名变，需重新指定；
      2) pod_selector=<label 如 app=vgateway>：每次命令前动态解析当前 pod，发版自动跟随（推荐）。
    """

    def __init__(self, provider="local", pod=None, ns="kr-local", timeout=600, pod_selector=None):
        self.provider = provider
        self.pod = pod
        self.ns = ns
        self.timeout = timeout
        self.pod_selector = pod_selector

    def _resolve_pod(self):
        if self.pod_selector:
            proc = subprocess.run(
                ["kubectl", "get", "pods", "-n", self.ns, "-l", self.pod_selector,
                 "-o", "jsonpath={.items[0].metadata.name}"],
                capture_output=True, text=True, timeout=30)
            name = (proc.stdout or "").strip()
            if not name:
                raise RuntimeError("未找到匹配 selector=%s 的 pod（发版切换中？稍后重试）" % self.pod_selector)
            return name
        return self.pod

    def _wrap(self, argv):
        if self.provider == "local":
            return argv
        if self.provider == "k8s":
            pod = self._resolve_pod()
            if not pod:
                raise ValueError("k8s 通道必须指定 --pod 或 --pod-selector")
            return ["kubectl", "exec", pod, "-n", self.ns, "--"] + argv
        raise ValueError("未知 provider: %s" % self.provider)

    def run(self, argv, timeout=None):
        """执行一次性命令，返回 CompletedProcess。"""
        cmd = self._wrap(argv)
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout or self.timeout)

    def spawn(self, argv):
        """启动持续输出命令（jstat 循环），返回 Popen。"""
        cmd = self._wrap(argv)
        return subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True)


def probe(runner, pid):
    """自检：确认能连上该 JVM。失败抛异常并带排查提示。"""
    proc = runner.run(["jcmd", str(pid), "VM.version"])
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            "无法连接 pid=%d：%s\n"
            "排查：先 jps -l 核对主类名；k8s 场景确认 pod 内装有 JDK（非 JRE，需含 jcmd/jstat）。"
            % (pid, err)
        )
    out = (proc.stdout or "").strip()
    return out.splitlines()[0] if out else "ok"


def find_java_pid(runner):
    """动态找目标 java 进程 PID（k8s 下 jps -l 找 app.jar，避免 shareProcessNamespace 后 pid 漂移）。

    发版后 java 进程 PID 可能变化，用此函数每次采集前重新探测更稳。
    """
    proc = runner.run(["jps", "-l"])
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and ".jar" in parts[1]:
            try:
                return int(parts[0])
            except ValueError:
                continue
    raise RuntimeError("未找到 java 进程（jps -l 无 .jar）：%s" % (proc.stdout or proc.stderr or ""))


def parse_jstat_line(line):
    """解析一行 jstat -gcutil 输出；header / 空行返回 None。"""
    parts = line.split()
    if len(parts) != len(JSTAT_FIELDS):
        return None
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        return None
    return dict(zip(JSTAT_FIELDS, vals))


def parse_histo(text):
    """解析 jcmd GC.class_histogram 输出 -> {class: (instances, bytes)}。

    输出形如：
        num     #instances         #bytes  class name
        ----------------------------------------------
           1:       1528376       61135040  [C
        ...
        Total   ...
    数据行以「N:」开头；header 不含冒号；末尾有 Total 行，一并跳过。
    """
    result = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts or not parts[0].endswith(":"):
            continue
        if len(parts) < 4:
            continue
        try:
            instances = int(parts[1])
            nbytes = int(parts[2])
        except ValueError:
            continue
        cls = " ".join(parts[3:])
        result[cls] = (instances, nbytes)
    return result


def capture_jstat(runner, pid_getter, interval_ms, out_csv, stop_event):
    """后台线程：持续读 jstat 输出逐行落 CSV，支持 pid/pod 漂移时自动重连。

    pid_getter: 无参 callable，返回当前 java pid（发版后用 find_java_pid 动态刷新）。
    发版导致 kubectl exec / jstat 中断时，等 5 秒后按新 pod + 新 pid 重连，曲线跨发版连续。
    """
    with open(out_csv, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts"] + JSTAT_FIELDS)
        while not stop_event.is_set():
            proc = None
            try:
                pid = pid_getter()
                proc = runner.spawn(["jstat", "-gcutil", str(pid), str(interval_ms)])
                for line in proc.stdout:
                    if stop_event.is_set():
                        break
                    row = parse_jstat_line(line)
                    if row is None:
                        continue
                    w.writerow([format(time.time(), ".3f")] + [row[k] for k in JSTAT_FIELDS])
                    f.flush()
            except Exception:
                pass  # 发版切换 / pod 未就绪，下面重试
            finally:
                if proc is not None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            if not stop_event.is_set():
                time.sleep(5)  # 切换窗口，稍等后重连


def capture_histo(runner, pid, out_tsv, all_objects=False):
    """抓一张对象构成快照，按字节降序落 TSV，并返回内存字典 {class:(inst,bytes)}。

    all_objects=False（默认）→ `GC.class_histogram`：先 Full GC 再统计 live 对象，
                          是「判泄漏」的正解（泄漏对象是被强引用牵着的 live）。
                          代价：每次采样触发一次 Full GC，采样间隔应设长（≥分钟级）。
    all_objects=True  → `GC.class_histogram -all`：统计堆内全部对象（含未回收 dead），
                          **不触发 Full GC**，不会污染 GC 曲线，适合高频采样；
                          但实例数含 dead、随 GC 频率波动，不适合直接判泄漏。
    """
    cmd = ["jcmd", str(pid), "GC.class_histogram"]
    if all_objects:
        cmd.append("-all")
    proc = runner.run(cmd)
    if proc.returncode != 0:
        raise RuntimeError("class_histogram 失败：%s" % (proc.stderr or proc.stdout).strip())
    histo = parse_histo(proc.stdout)
    with open(out_tsv, "w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["num", "instances", "bytes", "class"])
        for i, (cls, (inst, nbytes)) in enumerate(sorted(histo.items(), key=lambda kv: -kv[1][1]), 1):
            w.writerow([i, inst, nbytes, cls])
    return histo


def trigger_gc(runner, pid):
    """强制一次 Full GC（观测性质），返回 (是否成功, 输出)。"""
    proc = runner.run(["jcmd", str(pid), "GC.run"])
    return proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()


def _parse_jstat_gc_line(line):
    """解析一行 jstat -gc 输出，返回分区 KB dict。列:
    S0C S1C S0U S1U EC EU OC OU MC MU ... YGC YGCT FGC FGCT ..."""
    parts = line.split()
    if len(parts) < 18:
        return None
    try:
        v = [float(p) for p in parts]
    except ValueError:
        return None
    return {"s0u": v[2], "s1u": v[3], "eu": v[5], "ou": v[7], "mu": v[9],
            "ec": v[4], "oc": v[6], "mc": v[8], "ygc": v[12], "fgc": v[14]}


def capture_mem(runner, pid):
    """采一次内存快照：堆分区(jstat -gc) + 进程 RSS(/proc/<pid>/status)。

    返回 MB：young(年轻代已用) / old(老年代已用) / heap(堆已用) / metaspace /
    rss(进程物理内存) / offheap(堆外 = RSS - 堆 - 元空间)。
    """
    # 1) jstat -gc 取堆分区
    proc = runner.run(["jstat", "-gc", str(pid), "1000", "1"])
    last = None
    for line in (proc.stdout or "").splitlines():
        row = _parse_jstat_gc_line(line)
        if row:
            last = row
    if not last:
        raise RuntimeError("jstat -gc 无有效输出：%s" % (proc.stderr or proc.stdout).strip())

    young_kb = last["eu"] + last["s0u"] + last["s1u"]
    heap_kb = young_kb + last["ou"]
    meta_kb = last["mu"]

    # 2) 进程 RSS（Linux /proc；兜底 ps）
    rss_cmd = ("cat /proc/%d/status 2>/dev/null | grep VmRSS || ps -o rss= -p %d 2>/dev/null"
               % (pid, pid))
    rp = runner.run(["sh", "-c", rss_cmd])
    out = (rp.stdout or "").strip()
    rss_kb = 0
    if "VmRSS:" in out:
        try:
            rss_kb = int(out.split("VmRSS:")[1].split()[0])
        except Exception:
            rss_kb = 0
    elif out:
        try:
            rss_kb = int(out.split()[0])
        except Exception:
            rss_kb = 0

    mb = lambda kb: round(kb / 1024.0, 1)
    return {
        "young_mb": mb(young_kb),
        "old_mb": mb(last["ou"]),
        "heap_mb": mb(heap_kb),
        "metaspace_mb": mb(meta_kb),
        "rss_mb": mb(rss_kb),
        "offheap_mb": mb(max(0, rss_kb - heap_kb - meta_kb)),
    }
