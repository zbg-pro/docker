# -*- coding: utf-8 -*-
"""分析层：把采集到的原始数据按确定性规则算出「疑似泄漏 / 嫌疑类 / 真假」结论。

每一条规则都在下面注释「为什么这么判」，结论可复现、可人工核对，不做黑盒。
判读口径与《JVM内存泄漏手动排查手册》第四节「症状→结论速查表」对齐。

核心思路（也是手册的三步）：
  1) 先看曲线定疑似   —— analyze_trend 的「台阶信号 / 线性漂移 / 元空间 / GC 压力」
  2) 抓对象构成锁嫌疑 —— rank_suspects 的「多快照 diff + 稳定性加权排行」
  3) 手动 GC 验证真假 —— verify_after_gc 的「GC 后是否回落」
"""

import csv
import os

# 可调阈值（对应《设计方案》第 12 节待拍板项）
DEFAULT_DELTA_V = 15.0            # 老年代台阶信号阈值（百分点）
DEFAULT_DRIFT_WINDOW = 4 * 3600   # 线性漂移观察窗（秒）
MAX_REGRESS_POINTS = 5000         # 回归抽样上限，保证大样本仍够快

# 判为「JDK/语言运行时基础类型」的前缀，嫌疑榜里默认排除
# （这些占大头属正常，详见手册「判读要点」：[C、java.lang.String 等不必惊慌）
JDK_PREFIXES = ["[", "java.", "javax.", "jdk.", "sun.", "com.sun."]


# ---------- 数据加载 ----------

def load_jstat(csv_path):
    rows = []
    with open(csv_path, newline="") as f:
        for r in csv.DictReader(f):
            rows.append({k: float(v) for k, v in r.items()})
    return rows


def load_histo(path):
    histo = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            histo[r["class"]] = (int(r["instances"]), int(r["bytes"]))
    return histo


def _linreg(xs, ys):
    """一元线性回归，返回 (slope, r2)；样本 <10 返回 None。"""
    n = len(xs)
    if n < 10:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return None
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return slope, r2


# ---------- 1) 趋势判定 ----------

def analyze_trend(rows, delta_v=DEFAULT_DELTA_V, drift_window=DEFAULT_DRIFT_WINDOW):
    result = {
        "samples": len(rows),
        "duration_sec": round(rows[-1]["ts"] - rows[0]["ts"], 1) if len(rows) >= 2 else 0,
        "signals": [],
        "level": "unclear",
    }
    if len(rows) < 2:
        result["signals"].append({"name": "样本不足", "level": "unclear", "detail": "jstat 采样点过少"})
        return result

    # 1.1 老年代台阶信号（最可靠的泄漏签名）
    # 为什么这么判：每次 Full GC 后 O%（老年代使用率）都会瞬间下降。
    #   若「每次 GC 后的谷底」逐阶抬高，说明每一轮都有一批对象收不掉——这正是
    #   「真泄漏」的特征：强引用牵着对象，GC 无能为力，地板越来越高。
    valleys = []
    prev_fgc = None
    for i, r in enumerate(rows):
        fgc = int(r["FGC"])
        if prev_fgc is not None and fgc > prev_fgc:
            window = [rr["O"] for rr in rows[i:i + 5]]  # GC 之后 5 行内取 O 谷值
            valleys.append(min(window))
        prev_fgc = fgc

    if len(valleys) >= 2:
        non_dec = all(valleys[i] <= valleys[i + 1] for i in range(len(valleys) - 1))
        rise = valleys[-1] - valleys[0]
        detail = ("Full GC 共 %d 次，GC 后 O%% 谷值序列 [%s]，累计抬升 %.1fpp"
                  % (len(valleys), ", ".join("%.1f" % v for v in valleys), rise))
        if non_dec and rise >= delta_v:
            result["signals"].append({
                "name": "老年代台阶信号", "level": "leak",
                "detail": detail + "（谷值单调抬高 >= %dpp -> 疑似老年代泄漏）" % delta_v,
            })
        elif non_dec and len(valleys) >= 4 and rise > 0:
            result["signals"].append({
                "name": "老年代台阶信号", "level": "leak",
                "detail": detail + ("（谷值连续 %d 次单调抬高、方向明确 -> 疑似老年代泄漏；"
                                    "幅度虽 < %dpp，但每轮 GC 后地板都在抬）" % (len(valleys), delta_v)),
            })
        else:
            result["signals"].append({
                "name": "老年代台阶信号", "level": "normal",
                "detail": detail + "（未达判据：单调不降=%s，抬升 %.1fpp < %dpp）" % (non_dec, rise, delta_v),
            })
    else:
        result["signals"].append({
            "name": "老年代台阶信号", "level": "normal",
            "detail": "Full GC 次数 %d，不足 2 次，无法用台阶判据" % int(rows[-1]["FGC"]),
        })

    # 1.2 线性漂移信号（辅助佐证）
    # 为什么这么判：找一段「没有 Full GC 打断」的连续采样，若 O% 在其中稳定线性
    #   上升（R² 高），说明即使没有回收干预，对象也在持续涌入老年代。单独出现只给
    #   「关注」，不直接判泄漏，避免把正常业务增长误判。
    best_seg = []
    seg = []
    prev_fgc = None
    for r in rows:
        fgc = int(r["FGC"])
        if prev_fgc is not None and fgc != prev_fgc:
            if len(seg) > len(best_seg):
                best_seg = seg
            seg = []
        seg.append(r)
        prev_fgc = fgc
    if len(seg) > len(best_seg):
        best_seg = seg

    seg_span = best_seg[-1]["ts"] - best_seg[0]["ts"] if len(best_seg) >= 2 else 0
    if len(best_seg) >= 10 and seg_span >= drift_window:
        stride = max(1, len(best_seg) // MAX_REGRESS_POINTS)
        sub = best_seg[::stride]
        lr = _linreg([r["ts"] for r in sub], [r["O"] for r in sub])
        if lr:
            slope, r2 = lr
            per_hour = slope * 3600
            if slope > 0 and r2 >= 0.9:
                result["signals"].append({
                    "name": "线性漂移信号", "level": "watch",
                    "detail": "最长无 GC 段(%.1fh)内 O%% 以 %+.2fpp/小时 稳定上升（R²=%.2f）"
                              % (seg_span / 3600, per_hour, r2),
                })
            else:
                result["signals"].append({
                    "name": "线性漂移信号", "level": "normal",
                    "detail": "最长无 GC 段漂移 %+.2fpp/小时，R²=%.2f，未达判据" % (per_hour, r2),
                })
        else:
            result["signals"].append({"name": "线性漂移信号", "level": "normal", "detail": "回归样本不足"})
    else:
        result["signals"].append({
            "name": "线性漂移信号", "level": "normal",
            "detail": "最长无 GC 段仅 %.2fh，未达观察窗 %.0fh" % (seg_span / 3600, drift_window / 3600),
        })

    # 1.3 元空间信号（类加载泄漏）
    # 为什么这么判：M%（元空间）只涨不落 -> 动态生成类持续加载却不卸载
    #   （动态代理 / cglib / groovy 生成的类没被回收）-> 类加载泄漏。
    m_vals = [r["M"] for r in rows]
    m_rise = m_vals[-1] - m_vals[0]
    m_drop = max((m_vals[i] - m_vals[i + 1]) for i in range(len(m_vals) - 1))
    if m_rise >= 5.0 and m_drop <= 0.5:
        result["signals"].append({
            "name": "元空间信号", "level": "leak",
            "detail": "M%% %.1f%%->%.1f%%（+%.1fpp，最大回撤 %.2fpp）-> 疑似类加载泄漏"
                      % (m_vals[0], m_vals[-1], m_rise, m_drop),
        })
    else:
        result["signals"].append({
            "name": "元空间信号", "level": "normal",
            "detail": "M%% %.1f%%->%.1f%%（+%.1fpp，最大回撤 %.2fpp）" % (m_vals[0], m_vals[-1], m_rise, m_drop),
        })

    # 1.4 GC 压力信号
    # 为什么这么判：把采集时间等分两半，比较两半新增 Full GC 次数，后半明显多 ->
    #   说明回收压力在加重（往往是泄漏加剧的佐证）。
    fc = int(rows[0]["FGC"])
    lc = int(rows[-1]["FGC"])
    mid_fgc = int(rows[len(rows) // 2]["FGC"])
    first = mid_fgc - fc
    second = lc - mid_fgc
    if lc - fc > 0 and second > first * 1.2:
        result["signals"].append({
            "name": "GC 压力", "level": "watch",
            "detail": "后半段新增 Full GC %d 次 > 前半段 %d 次的 1.2 倍，GC 压力在加重" % (second, first),
        })
    else:
        result["signals"].append({
            "name": "GC 压力", "level": "normal",
            "detail": "前半段 %d 次 vs 后半段 %d 次新增 Full GC（总 %d 次）" % (first, second, lc - fc),
        })

    order = {"leak": 2, "watch": 1, "normal": 0, "unclear": 0}
    result["level"] = max((s["level"] for s in result["signals"]), key=lambda l: order.get(l, 0))
    return result


# ---------- 2) 嫌疑类排行 ----------

def is_business_class(cls, pkgs):
    if not pkgs:
        return True
    return any(cls.startswith(p) for p in pkgs)


def is_jdk_class(cls):
    return any(cls.startswith(p) for p in JDK_PREFIXES)


def rank_suspects(snapshots, business_pkgs, topn):
    """多快照 diff：对每个业务类算实例/字节增量 + 稳定性，加权排行。

    为什么用「字节增量 x 一路上涨占比」作为综合分：
      - 字节增量大 -> 涨得多，嫌疑大；
      - 一路上涨占比高（每次相邻快照都在涨）-> 是稳定单向泄漏，而非来回波动；
      - 两者相乘，既看「涨了多少」又惩罚「涨涨跌跌」的噪声。
    """
    if not snapshots:
        return []
    all_cls = set()
    for s in snapshots:
        all_cls.update(s.keys())

    stats = []
    for cls in all_cls:
        if not is_business_class(cls, business_pkgs) or is_jdk_class(cls):
            continue
        counts = [s.get(cls, (0, 0))[0] for s in snapshots]
        byts = [s.get(cls, (0, 0))[1] for s in snapshots]
        dn = counts[-1] - counts[0]
        if dn <= 0:                      # 实例数没涨就不算嫌疑
            continue
        db = byts[-1] - byts[0]
        n_adj = len(counts) - 1
        pos = sum(1 for i in range(n_adj) if counts[i + 1] > counts[i])
        stab = (pos / n_adj) if n_adj > 0 else 0.0
        score = db * stab
        stats.append({
            "className": cls,
            "instances": counts,
            "bytes": byts,
            "deltaInstances": dn,
            "deltaBytes": db,
            "stab": round(stab, 3),
            "score": round(score, 1),
        })
    stats.sort(key=lambda r: -r["score"])
    return stats[:topn]


# ---------- 3) 真假泄漏验证 ----------

def _tail_growth(counts, k=3):
    """最后 k 个采样点的净增长（判断是否已到平台）。"""
    if len(counts) < 2:
        return 0
    tail = counts[-k:] if len(counts) >= k else counts
    return tail[-1] - tail[0]


def verify_after_gc(snapshots, after_histo, suspects):
    """综合判定：可回收 / 有界稳态 / 疑似真泄漏。

    关键改进：区分「有界稳态」与「无界增长」，避免把「涨到某个值就平的
    业务对象（如持仓快照固定 68 个）」误判成真泄漏：

      1) GC 后实例数回落到初值附近            → reclaimed（可回收/假泄漏）
      2) GC 后仍高位，但末段已趋平            → bounded（有界稳态，业务正常）
         若期间整体增长明显，附「建议更长窗口复核」提示
      3) GC 后仍高位，且末段仍在显著增长      → leak（疑似真泄漏，持续无界增长）
    """
    if not after_histo or not suspects:
        return []
    verdict = []
    for s in suspects:
        cls = s["className"]
        counts = s["instances"]
        first = counts[0]
        last = counts[-1]
        after = after_histo.get(cls, (0, 0))[0]

        tail_growth = _tail_growth(counts, k=3)
        overall_growth = last - first
        grow_threshold = max(5, 0.1 * max(first, 1))  # 末段仍在涨的判据

        if after <= first * 1.1:
            v, m = "reclaimed", "可回收（假泄漏/缓存）"
        elif tail_growth > grow_threshold and overall_growth > 5:
            v, m = "leak", "疑似真泄漏（末段仍持续增长、GC 收不掉）"
        else:
            v = "bounded"
            if overall_growth > max(10, 2 * first):
                m = "有界稳态（已达平台，但期间增长明显，建议更长窗口复核）"
            else:
                m = "有界稳态（业务正常）"

        verdict.append({
            "className": cls,
            "firstInstances": first,
            "lastInstances": last,
            "afterGcInstances": after,
            "tailGrowth": tail_growth,
            "overallGrowth": overall_growth,
            "verdict": v,
            "meaning": m,
        })
    return verdict


# ---------- 4) 内存总览（堆 / 元空间 / RSS / 堆外） ----------

def load_mem(csv_path):
    rows = []
    if not os.path.exists(csv_path):
        return rows
    with open(csv_path, newline="") as f:
        for r in csv.DictReader(f):
            rows.append({k: float(v) for k, v in r.items()})
    return rows


def analyze_memory(rows):
    """分析 堆 / 元空间 / RSS / 堆外 的增长，识别「堆外泄漏」。

    为什么这么判：
      - 堆泄漏：堆已用持续涨（老年代台阶信号已覆盖，这里从绝对值复核）。
      - 堆外泄漏：RSS（进程物理内存）涨，但堆和元空间都不涨 → 涨的是堆外
        （DirectByteBuffer / 线程栈 / CodeCache / JVM native），jstat 堆曲线看不到。
    """
    if len(rows) < 2:
        return {"samples": len(rows), "signals": [], "level": "unclear"}

    def d(k):
        return round(rows[-1][k] - rows[0][k], 1)

    heap_g, meta_g, rss_g, off_g = d("heap_mb"), d("metaspace_mb"), d("rss_mb"), d("offheap_mb")
    threshold = 50.0  # MB
    signals = []
    if rss_g > threshold and heap_g < 30 and off_g > threshold:
        signals.append({"name": "堆外内存增长信号", "level": "leak",
            "detail": ("RSS %+.0fMB，但堆仅 %+.0fMB、元空间 %+.0fMB → 堆外 %+.0fMB。"
                       "堆外增长 jstat 看不到，疑似 DirectBuffer/线程栈/CodeCache 泄漏")
                      % (rss_g, heap_g, meta_g, off_g)})
    elif rss_g > threshold:
        signals.append({"name": "RSS 增长", "level": "watch",
            "detail": "RSS %+.0fMB（堆 %+.0fMB、元空间 %+.0fMB、堆外 %+.0fMB）"
                      % (rss_g, heap_g, meta_g, off_g)})
    else:
        signals.append({"name": "RSS 稳定", "level": "normal",
            "detail": "RSS %+.0fMB、堆 %+.0fMB、元空间 %+.0fMB、堆外 %+.0fMB（均稳定）"
                      % (rss_g, heap_g, meta_g, off_g)})
    order = {"leak": 2, "watch": 1, "normal": 0, "unclear": 0}
    level = max((s["level"] for s in signals), key=lambda l: order.get(l, 0))
    return {
        "samples": len(rows),
        "first": rows[0], "last": rows[-1],
        "heap_growth": heap_g, "metaspace_growth": meta_g,
        "rss_growth": rss_g, "offheap_growth": off_g,
        "signals": signals, "level": level,
    }


# ---------- 总入口 ----------

def analyze(csv_path, histo_dir, after_gc_path, business_pkgs, topn):
    rows = load_jstat(csv_path)
    trend = analyze_trend(rows)

    snapshots = []
    for f in sorted(os.listdir(histo_dir)):
        if f.endswith(".tsv"):
            snapshots.append(load_histo(os.path.join(histo_dir, f)))

    suspects = rank_suspects(snapshots, business_pkgs, topn)
    after = load_histo(after_gc_path) if after_gc_path and os.path.exists(after_gc_path) else None
    verdict = verify_after_gc(snapshots, after, suspects)

    return {
        "trend": trend,
        "suspects": suspects,
        "verdict": verdict,
        "snapshot_count": len(snapshots),
        "start_ts": rows[0]["ts"] if rows else None,
        "end_ts": rows[-1]["ts"] if rows else None,
    }
