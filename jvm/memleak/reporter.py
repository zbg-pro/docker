# -*- coding: utf-8 -*-
"""报告层：把分析结果落成 report.md（人读 + 内嵌 AI prompt）与 json。

report.md 每段结论都带「判据 + 原始依据 + 为什么这么判」，方便你自己复核原理；
末尾给一段可直接复制的 prompt，把结论 + 源码路径一次喂给 AI 做归因。
"""

import json
import os
import time

LEVEL_ZH = {"leak": "疑似泄漏", "watch": "关注", "normal": "正常", "unclear": "无法判断"}


def _fmt_ts(ts):
    if ts is None:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _fmt_dur(sec):
    if sec in (None, 0):
        return "-"
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    return "%dh%dm%ds" % (h, m, s)


def render_report(service, project, business_pkgs, analysis, out_dir, mem_analysis=None):
    trend = analysis["trend"]
    suspects = analysis["suspects"]
    verdict = analysis["verdict"]
    start = analysis["start_ts"]
    end = analysis["end_ts"]

    L = []
    A = L.append

    A("# JVM 内存泄漏自动采集报告")
    A("")
    A("- 服务：`%s`" % (service or "(未指定)"))
    A("- 采集时段：%s ~ %s（%s）" % (_fmt_ts(start), _fmt_ts(end), _fmt_dur(trend["duration_sec"])))
    A("- 采样点：%d 行 jstat；对象快照：%d 张" % (trend["samples"], analysis["snapshot_count"]))
    A("- 业务包过滤：`%s`" % ", ".join(business_pkgs))
    A("- 源码仓库：`%s`" % project)
    A("")
    A("---")
    A("")
    if mem_analysis and mem_analysis.get("samples", 0) >= 2:
        f0 = mem_analysis["first"]
        f1 = mem_analysis["last"]
        A("## 内存总览（堆 / 元空间 / RSS / 堆外）")
        A("")
        A("| 指标 | 开始 | 结束 | 变化 |")
        A("|---|---|---|---|")
        A("| 堆已用（年轻+老年代） | %.0f MB | %.0f MB | %+.0f MB |"
          % (f0["heap_mb"], f1["heap_mb"], mem_analysis["heap_growth"]))
        A("| 元空间 | %.0f MB | %.0f MB | %+.0f MB |"
          % (f0["metaspace_mb"], f1["metaspace_mb"], mem_analysis["metaspace_growth"]))
        A("| 进程 RSS（物理内存） | %.0f MB | %.0f MB | %+.0f MB |"
          % (f0["rss_mb"], f1["rss_mb"], mem_analysis["rss_growth"]))
        A("| 堆外（RSS − 堆 − 元空间） | %.0f MB | %.0f MB | %+.0f MB |"
          % (f0["offheap_mb"], f1["offheap_mb"], mem_analysis["offheap_growth"]))
        A("")
        A("> 判读：**堆涨 + RSS 涨** = 堆内泄漏；**堆不涨 + RSS 涨（堆外涨）** = 堆外泄漏（DirectBuffer/线程栈/CodeCache，jstat 看不到）。")
        A("")
        for sig in mem_analysis["signals"]:
            A("- （%s）**%s**：%s" % (LEVEL_ZH.get(sig["level"], sig["level"]), sig["name"], sig["detail"]))
        A("")
        A("---")
        A("")
    A("## 一、趋势判定（先看曲线定疑似）")
    A("")
    A("综合结论：**%s**" % LEVEL_ZH.get(trend["level"], trend["level"]))
    A("")
    for sig in trend["signals"]:
        A("- （%s）**%s**：%s" % (LEVEL_ZH.get(sig["level"], sig["level"]), sig["name"], sig["detail"]))
    A("")
    A("### 判读口径（为什么这么判）")
    A("")
    A("- **老年代台阶信号**：每次 Full GC 后 O% 都会骤降，若「每次 GC 后的谷底」逐阶抬高且累计 ≥15pp，说明每轮都有一批对象收不掉 → 最可靠的泄漏签名。")
    A("- **线性漂移信号**：无 Full GC 打断的窗口内 O% 稳定线性上升（R²≥0.9）→ 辅助佐证，单独出现只是「关注」。")
    A("- **元空间信号**：M% 只涨不落 → 动态生成类持续加载不卸载（代理/cglib/groovy）→ 类加载泄漏。")
    A("- **GC 压力**：后半段时间新增 Full GC 次数明显多于前半段 → 泄漏在加重。")
    A("")
    A("---")
    A("")
    A("## 二、嫌疑类排行（抓对象构成锁嫌疑）")
    A("")
    A("算法：对每张对象快照做 diff，按「字节增量 × 一路上涨占比」加权排序；只保留业务包且实例数在增长的类。")
    A("")
    if suspects:
        A("| # | 类名 | 实例增量 | 字节增量 | 一路上涨占比 | 综合分 |")
        A("|---|---|---|---|---|---|")
        for i, s in enumerate(suspects, 1):
            A("| %d | `%s` | %+d | %+d | %.2f | %.0f |"
              % (i, s["className"], s["deltaInstances"], s["deltaBytes"], s["stab"], s["score"]))
        A("")
        A("### 每个嫌疑类的实例增长曲线（可自己核对）")
        A("")
        for s in suspects:
            A("- `%s`：%s" % (s["className"], ", ".join(str(n) for n in s["instances"])))
    else:
        A("未发现符合条件（业务包 + 实例增长）的嫌疑类。")
    A("")
    A("---")
    A("")
    A("## 三、真假泄漏验证（手动 GC 后对比）")
    A("")
    if verdict:
        A("| 类名 | 初值实例 | 末值实例 | GC 后实例 | 判定 |")
        A("|---|---|---|---|---|")
        for v in verdict:
            A("| `%s` | %d | %d | %d | %s |"
              % (v["className"], v["firstInstances"], v["lastInstances"], v["afterGcInstances"], v["meaning"]))
    else:
        if not suspects:
            A("本次未发现嫌疑类，无需真假判定。")
        else:
            A("未做 GC 验证（--skip-gc 或未采集到快照）。")
    A("")
    A("> 判断口径：GC 后实例回落到初值附近 → 可回收（假泄漏/缓存）；仍保持高位 → 真泄漏（强引用一直牵着）。")
    A("")
    A("---")
    A("")
    A("## 四、交给 AI 归因（把结论 + 源码喂给 AI）")
    A("")
    A("复制下面这段给 AI，让它在源码里定位「谁牵着嫌疑对象不放」：")
    A("")
    A("```text")
    A("你是 Java 内存泄漏分析专家。以下是服务 %s 在 %s ~ %s 的自动化采集报告。"
      % (service or "(未指定)", _fmt_ts(start), _fmt_ts(end)))
    A("【趋势】综合结论 %s" % LEVEL_ZH.get(trend["level"], trend["level"]))
    for sig in trend["signals"]:
        A("  - %s: %s" % (sig["name"], sig["detail"]))
    A("【嫌疑类 TopN】%s" % [(s["className"], s["deltaInstances"], s["deltaBytes"]) for s in suspects])
    A("【真假验证】%s" % [(v["className"], v["verdict"], v["meaning"]) for v in verdict])
    A("")
    A("请结合源码仓库 %s，按上面「判读口径」的思路：" % project)
    A("1. 对每个嫌疑类，定位它的持有者：谁在 add/put/register 它却从不清理（无界缓存? 监听器未反注册? Map 只增不减? 线程未回收?）。")
    A("2. 给出关联对象（引用链）：嫌疑对象 ← 持有它的容器 ← 谁向容器写入 ← 写入代码位置。")
    A("3. 若仅凭源码无法确定持有者，指出需要 dump 后应重点看哪个类的 dominator 分支。")
    A("4. 最终输出：类名、关联对象、代码位置（文件:行）、成因、修复建议。")
    A("```")
    A("")
    A("---")
    A("")
    A("### 中间产物（想自己深入分析就看这些）")
    A("")
    A("- `jstat.csv`：原始 GC 曲线，所有判据从这里算出，可 Excel/tail 自己回看。")
    A("- `histo/`：每张对象快照 TSV，可做任意两两对比。")
    A("- `after_gc.tsv`：Full GC 后快照，用于真假验证。")
    A("- `suspects.json` / `verdict.json`：机读结构化结论。")
    A("")

    with open(os.path.join(out_dir, "report.md"), "w") as f:
        f.write("\n".join(L))
    with open(os.path.join(out_dir, "suspects.json"), "w") as f:
        json.dump(suspects, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "verdict.json"), "w") as f:
        json.dump(verdict, f, ensure_ascii=False, indent=2)
