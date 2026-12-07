#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ktool —— kubectl 交互式效率工具（纯只读）

用法: python3 ktool.py [-n 命名空间] [pod关键字]
依赖: Python3 标准库 + 本机 kubectl
"""
import argparse
import base64
import json
import re
import shutil
import subprocess
import sys

NS_DEFAULT = "kr-local"


class C:
    """ANSI 颜色"""
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31;1m"
    GREEN = "\033[32;1m"
    YELLOW = "\033[33;1m"
    CYAN = "\033[36;1m"


JVM_RE = re.compile(r"JAVA|JVM|OPTS|TOOL_OPTIONS|HEAP|Xms|Xmx", re.I)


def run(args):
    """执行命令, 返回 (returncode, stdout, stderr)"""
    p = subprocess.run(args, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True)
    return p.returncode, p.stdout, p.stderr


def die_if(rc, err, ctx):
    """非 0 退出码时打印红色错误, 返回是否失败 (过滤 kubectl 的 E1 噪音行)"""
    if rc != 0:
        lines = [ln for ln in err.strip().splitlines()
                 if not re.match(r"^E\d{4}\s", ln)]
        print(f"{C.RED}✗ {ctx}{C.RESET}")
        if lines:
            print("\n".join(lines[:5]))
        return True
    return False


def ask(prompt, default=None):
    """读取输入; Ctrl+C/D 返回 None 表示取消, 空输入返回 default 或空串"""
    try:
        s = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if s:
        return s
    return default if default is not None else ""


def stream(args, flt=None, hl=None, follow=False):
    """流式执行 kubectl, 逐行处理输出, Ctrl+C 终止回菜单
    flt: 只显示包含该子串的行; hl: 全部显示但命中子串标红"""
    tip = "Ctrl+C 停止跟踪" if follow else "Ctrl+C 中断"
    print(f"{C.DIM}—— {tip} ——{C.RESET}")
    proc = None
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        for line in proc.stdout:
            if flt and flt not in line:
                continue
            if hl:
                line = line.replace(hl, f"{C.RED}{hl}{C.RESET}")
            sys.stdout.write(line)
            sys.stdout.flush()
        proc.wait()
        if proc.returncode not in (0, None, -2, -15):
            print(f"{C.RED}kubectl 异常退出 (码 {proc.returncode})"
                  f"{C.DIM}, 若输出为空可能是错误行被过滤, 可去掉过滤关键字重试{C.RESET}")
    except KeyboardInterrupt:
        print()
    finally:
        if proc:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)  # 回收子进程, 避免僵尸
            except Exception:
                pass


# ---------- pod / 容器选择 ----------

def list_pods(ns, kw):
    rc, out, err = run(["kubectl", "get", "pods", "-n", ns])
    if die_if(rc, err, f"获取 pod 列表失败 (ns={ns})"):
        return []
    rows = []
    for ln in out.strip().splitlines()[1:]:
        parts = ln.split()
        if not parts:
            continue
        # RESTARTS 列在部分 k8s 版本带 "(xx ago)" 后缀, 列数不定
        name, ready, status = parts[0], parts[1], parts[2]
        restarts = " ".join(parts[3:-1])
        age = parts[-1]
        if kw and kw not in name:
            continue
        rows.append((name, ready, status, restarts, age))
    return rows


def choose(items, title, render):
    """通用序号选择, 返回下标; q/空/Ctrl+C 返回 None"""
    print(f"\n{C.BOLD}{title}{C.RESET}")
    for i, it in enumerate(items, 1):
        print(f"  {C.CYAN}{i}{C.RESET}) {render(it)}")
    while True:
        s = ask("选择序号(q=返回): ")
        if not s or s.lower() in ("q", "b"):
            return None
        if s.isdigit() and 1 <= int(s) <= len(items):
            return int(s) - 1
        print(f"{C.YELLOW}无效输入{C.RESET}")


def pick_pod(state, kw_hint=None):
    while True:
        ns = state["ns"]
        hint = f", 回车默认 {kw_hint}" if kw_hint else ""
        kw = ask(f"\npod 关键字(空=全部{hint}, c=切环境, n=切ns, "
                 f"ctx={state['ctx']} ns={ns}): ")
        if kw is None:  # Ctrl+C/D 退出工具
            return None
        if kw == "c":
            if act_switch_context(state):
                return ""  # 环境已变, 回到主循环重选
            continue
        if kw == "n":
            act_switch_ns(state)
            continue  # ns 已变, 重新列 pod
        if not kw:
            kw = kw_hint  # 空 = 用预填关键字, 无预填则列全部
        kw_hint = None
        rows = list_pods(state["ns"], kw)
        if not rows:
            print(f"{C.YELLOW}没有匹配的 pod{C.RESET}")
            continue
        idx = choose(rows, f"匹配到 {len(rows)} 个 pod:",
                     lambda r: f"{r[0]}  {r[1]} {r[2]}  重启:{r[3]}  {r[4]}")
        return rows[idx][0] if idx is not None else None


def pick_container(pod, ns):
    rc, out, err = run(["kubectl", "get", "pod", pod, "-n", ns,
                        "-o", "jsonpath={.spec.containers[*].name}"])
    if die_if(rc, err, f"获取容器失败 ({pod})"):
        return None
    names = out.split()
    if not names:
        print(f"{C.RED}pod 无常规容器{C.RESET}")
        return None
    if len(names) == 1:
        return names[0]
    idx = choose(names, f"pod {pod} 有 {len(names)} 个容器:", lambda n: n)
    return names[idx] if idx is not None else None


# ---------- 日志操作 ----------

def ask_filter():
    return ask("过滤关键字(空=不过滤): ")


def act_logs_since(pod, cont, ns):
    n = ask("最近几分钟[5]: ")
    if n is None:  # Ctrl+C 取消, 回菜单
        return
    if not n:
        n = "5"
    since = f"{n}m" if n.isdigit() else n  # 支持 1h/30s 等原生写法
    stream(["kubectl", "logs", pod, "-n", ns, "-c", cont, f"--since={since}"],
           flt=ask_filter())


def act_follow(pod, cont, ns):
    stream(["kubectl", "logs", pod, "-n", ns, "-c", cont, "-f", "--tail=200"],
           flt=ask_filter(), follow=True)


def act_follow_hl(pod, cont, ns):
    kw = ask("高亮关键字(空=纯跟随): ")
    stream(["kubectl", "logs", pod, "-n", ns, "-c", cont, "-f", "--tail=200"],
           hl=kw or None, follow=True)


def act_tail(pod, cont, ns):
    stream(["kubectl", "logs", pod, "-n", ns, "-c", cont, "--tail=200"],
           flt=ask_filter())


# ---------- 环境变量 / deploy ----------

def print_env_lines(lines, title):
    print(f"\n{C.BOLD}{title}{C.RESET}")
    for ln in sorted(lines):
        if JVM_RE.search(ln.split("=", 1)[0]):
            print(f"  {C.YELLOW}{ln}{C.RESET}")
        else:
            print(f"  {ln}")


def act_env(pod, cont, ns):
    rc, out, err = run(["kubectl", "exec", pod, "-n", ns, "-c", cont, "--", "env"])
    if die_if(rc, err, f"exec 失败 ({pod}/{cont})"):
        return
    print_env_lines(out.strip().splitlines(),
                    f"运行时环境变量 ({pod}/{cont})")


def find_deployment(pod, ns):
    """按 pod labels 匹配 deploy 的 selector, 返回 (deploy_dict, 错误信息)"""
    rc, out, err = run(["kubectl", "get", "pod", pod, "-n", ns, "-o", "json"])
    if rc != 0:
        return None, err
    plabels = json.loads(out)["metadata"].get("labels", {})
    rc, out, err = run(["kubectl", "get", "deploy", "-n", ns, "-o", "json"])
    if rc != 0:
        return None, err
    for d in json.loads(out)["items"]:
        sel = d["spec"].get("selector", {}).get("matchLabels", {})
        if sel and all(plabels.get(k) == v for k, v in sel.items()):
            return d, None
    return None, "找不到对应的 Deployment (可能是裸 pod 或 selector 不匹配)"


def fmt_env_decl(e):
    nm = e.get("name", "?")
    if e.get("value") is not None:
        return f"{nm} = {e['value']}"
    vf = e.get("valueFrom", {})
    if "configMapKeyRef" in vf:
        r = vf["configMapKeyRef"]
        return f"{nm} <- ConfigMap {r.get('name')}/{r.get('key')}"
    if "secretKeyRef" in vf:
        r = vf["secretKeyRef"]
        return f"{nm} <- Secret {r.get('name')}/{r.get('key')}"
    if "fieldRef" in vf:
        return f"{nm} <- field {vf['fieldRef'].get('fieldPath')}"
    return f"{nm} <- {list(vf) or '空'}"


def fmt_probe(p):
    if p.get("httpGet"):
        h = p["httpGet"]
        return f"http {h.get('path', '/')}:{h.get('port')}"
    if p.get("tcpSocket"):
        return f"tcp :{p['tcpSocket'].get('port')}"
    if p.get("exec"):
        return "exec " + " ".join(p["exec"].get("command", []))[:60]
    return "?"


def show_deploy(d, ns):
    spec, st = d["spec"], d.get("status", {})
    tpl = spec["template"]["spec"]
    print(f"\n{C.BOLD}Deployment: {ns}/{d['metadata']['name']}{C.RESET}")
    strat = spec.get("strategy", {})
    extra = ""
    if strat.get("type") == "RollingUpdate" and "rollingUpdate" in strat:
        ru = strat["rollingUpdate"]
        extra = f"  maxSurge={ru.get('maxSurge', '-')} maxUnavailable={ru.get('maxUnavailable', '-')}"
    print(f"  副本: desired={st.get('replicas', '?')} ready={st.get('readyReplicas', 0)}"
          f"  策略: {strat.get('type', 'RollingUpdate')}{extra}")
    conts = tpl.get("containers", [])
    init = tpl.get("initContainers", [])
    print(f"  容器: {len(conts)}" + (f" + init {len(init)}" if init else ""))
    for ct in conts:
        print(f"\n  {C.CYAN}◆ {ct['name']}{C.RESET}  镜像: {ct['image']}")
        r = ct.get("resources", {})
        req, lim = r.get("requests", {}), r.get("limits", {})
        print(f"    资源: requests cpu={req.get('cpu', '-')} mem={req.get('memory', '-')}"
              f" | limits cpu={lim.get('cpu', '-')} mem={lim.get('memory', '-')}")
        if ct.get("command") or ct.get("args"):
            print(f"    Command: {' '.join(ct.get('command', []))}")
            print(f"    Args: {' '.join(ct.get('args', []))}")
        env = ct.get("env", [])
        if env:
            print(f"    Env 声明 ({len(env)}):")
            for e in env:
                line = fmt_env_decl(e)
                mark = C.YELLOW if JVM_RE.search(e.get("name", "")) else ""
                print(f"      {mark}{line}{C.RESET}")
        for pn in ("startupProbe", "livenessProbe", "readinessProbe"):
            p = ct.get(pn)
            if p:
                print(f"    {pn}: {fmt_probe(p)}"
                      f"  delay={p.get('initialDelaySeconds', 0)}"
                      f" period={p.get('periodSeconds', 10)}")


def act_deploy(pod, ns):
    d, err = find_deployment(pod, ns)
    if d is None:
        print(f"{C.RED}✗ {err}{C.RESET}")
    else:
        show_deploy(d, ns)


def act_exec(pod, cont, ns):
    print(f"{C.DIM}已进入容器, 输入 exit 返回菜单{C.RESET}")
    try:
        subprocess.run(["kubectl", "exec", "-it", pod, "-n", ns, "-c", cont, "--", "sh"])
    except KeyboardInterrupt:
        print()  # 建连瞬间 Ctrl+C 回菜单而非退出工具


# ---------- 重启 pod ----------

def act_restart(pod, ns):
    """删除 pod, ReplicaSet 自动拉起新 pod; 返回 True 表示需要回到 pod 选择层"""
    print(f"{C.YELLOW}⚠ 将删除 pod {pod}, 由 ReplicaSet 自动拉起新 pod{C.RESET}")
    if ask("确认重启? 输入 yes 执行: ") != "yes":
        print("已取消")
        return False
    rc, out, err = run(["kubectl", "delete", "pod", pod, "-n", ns])
    if die_if(rc, err, "重启失败"):
        return False
    print(f"{C.GREEN}✓ 已删除, 新 pod 拉起中 (旧 pod 名已失效){C.RESET}")
    return True


# ---------- 配置搜索 ----------

def search_deploy_env(d, cont, kw):
    """搜 deploy 的 env 声明与启动 args (含 JAVA_OPTS), 命中数返回"""
    found = 0
    low = kw.lower()
    for ct in d["spec"]["template"]["spec"].get("containers", []):
        if ct["name"] != cont:
            continue
        for e in ct.get("env", []):
            line = fmt_env_decl(e)
            if low in line.lower():
                print(f"  {C.CYAN}[deploy-env]{C.RESET} {line}")
                found += 1
        args = " ".join(ct.get("command", [])) + " " + " ".join(ct.get("args", []))
        if args.strip() and low in args.lower():
            print(f"  {C.CYAN}[deploy-args]{C.RESET} {args.strip()}")
            found += 1
    return found


def _grep_volume_content(label, content, low):
    """按行搜挂载内容, 返回命中数"""
    found = 0
    for i, ln in enumerate(str(content).splitlines(), 1):
        if low in ln.lower():
            print(f"  {C.CYAN}[{label}]{C.RESET} {i}: {ln.strip()}")
            found += 1
    return found


def search_volumes(d, ns, kw):
    """搜 pod 挂载的 ConfigMap 与 Secret 内容 (secret 值 base64 解码)"""
    found = 0
    low = kw.lower()
    for v in d["spec"]["template"]["spec"].get("volumes", []):
        cm, sec = v.get("configMap"), v.get("secret")
        if cm:
            name = cm.get("name")
            rc, out, err = run(["kubectl", "get", "configmap", name, "-n", ns, "-o", "json"])
            if rc != 0:
                continue
            data = json.loads(out).get("data", {})
            for fn, content in data.items():
                found += _grep_volume_content(f"configmap:{name}:{fn}", content, low)
        if sec:
            name = sec.get("secretName")
            rc, out, err = run(["kubectl", "get", "secret", name, "-n", ns, "-o", "json"])
            if rc != 0:
                continue
            for fn, b64 in json.loads(out).get("data", {}).items():
                try:
                    content = base64.b64decode(b64).decode("utf-8", "replace")
                except Exception:
                    continue
                found += _grep_volume_content(f"secret:{name}:{fn}", content, low)
    return found


def search_apollo(pod, cont, ns, d, kw):
    """从容器内 curl Apollo 开放 API 拉配置后本地过滤"""
    envs = {}
    for ct in d["spec"]["template"]["spec"].get("containers", []):
        if ct["name"] != cont:
            continue
        for e in ct.get("env", []):
            if e.get("value") is not None:
                envs[e["name"]] = e["value"]
    meta, app_id = envs.get("apollo.meta"), envs.get("app.id")
    if not meta or not app_id:
        print(f"  {C.DIM}[apollo] 未配置 apollo.meta / app.id, 跳过{C.RESET}")
        return 0
    low = kw.lower()
    found = 0
    namespaces = envs.get("apollo.bootstrap.namespaces", "application")
    for nsname in [s.strip() for s in namespaces.split(",") if s.strip()]:
        rc, out, err = run(["kubectl", "exec", pod, "-n", ns, "-c", cont, "--",
                            "curl", "-s", "-m", "5",
                            f"{meta}/configs/{app_id}/default/{nsname}"])
        if rc != 0 or not out.strip():
            print(f"  {C.DIM}[apollo:{nsname}] 容器内 curl 不可达, 跳过{C.RESET}")
            continue
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            print(f"  {C.DIM}[apollo:{nsname}] 响应非 JSON, 跳过{C.RESET}")
            continue
        if "error" in data or "status" in data:
            print(f"  {C.DIM}[apollo:{nsname}] API 返回 {data.get('status', '?')}"
                  f" {data.get('error', '')}, Apollo 需鉴权或不可达, 跳过{C.RESET}")
            continue
        for k, v in (data.get("configurations") or {}).items():
            if low in k.lower() or low in str(v).lower():
                print(f"  {C.YELLOW}[apollo:{nsname}]{C.RESET} {k} = {v}")
                found += 1
    return found


def act_search_config(pod, cont, ns):
    kw = ask("配置关键字(必填): ")
    if not kw:
        return
    print(f"\n{C.BOLD}搜索配置: \"{kw}\" (deploy env / ConfigMap / Secret / Apollo){C.RESET}")
    d, err = find_deployment(pod, ns)
    if d is None:
        print(f"{C.RED}✗ {err}{C.RESET}")
        return
    found = search_deploy_env(d, cont, kw)
    found += search_volumes(d, ns, kw)
    found += search_apollo(pod, cont, ns, d, kw)
    print(f"{C.BOLD}共命中 {found} 条{C.RESET}"
          + ("" if found else f" {C.DIM}(jar 内 yml / 运行时合并值请用菜单 7 进容器查看){C.RESET}"))


# ---------- 环境 / namespace 切换 ----------

def get_current_context():
    rc, out, err = run(["kubectl", "config", "current-context"])
    return out.strip() if rc == 0 and out.strip() else "?"


def list_contexts():
    """kubectl config get-contexts, 返回 [(name, cluster), ...]"""
    rc, out, err = run(["kubectl", "config", "get-contexts"])
    if rc != 0:
        return []
    rows = []
    for ln in out.strip().splitlines()[1:]:
        parts = ln.split()
        if not parts:
            continue
        name = parts[1] if parts[0] == "*" else parts[0]
        cluster = parts[2] if parts[0] == "*" and len(parts) > 2 else (
            parts[1] if len(parts) > 1 else "")
        rows.append((name, cluster))
    return rows


def act_switch_context(state):
    """切换 context; True = 已切换, 需回到 pod 选择层"""
    rows = list_contexts()
    if not rows:
        print(f"{C.RED}✗ 读取 context 列表失败 (检查 KUBECONFIG/~/.kube/config){C.RESET}")
        return False
    idx = choose(rows, "选择环境(context):", lambda r: r[0])
    if idx is None:
        return False
    name = rows[idx][0]
    rc, out, err = run(["kubectl", "config", "use-context", name])
    if die_if(rc, err, f"切换到 {name} 失败"):
        return False
    state["ctx"] = name
    state["ns"] = NS_DEFAULT
    print(f"{C.GREEN}✓ 已切换到 {name}, ns 重置为 {NS_DEFAULT}{C.RESET}")
    return True


def act_switch_ns(state):
    rc, out, err = run(["kubectl", "get", "namespaces"])
    if die_if(rc, err, "获取 namespace 列表失败"):
        return False
    names = [ln.split()[0] for ln in out.strip().splitlines()[1:] if ln.strip()]
    idx = choose(names, f"切换 namespace (当前 {state['ns']}):", lambda n: n)
    if idx is None:
        return False
    state["ns"] = names[idx]
    print(f"{C.GREEN}✓ ns 已切换为 {state['ns']}{C.RESET}")
    return True


# ---------- 菜单 ----------

def pod_menu(pod, cont, state):
    ns = state["ns"]
    while True:
        print(f"\n{C.BOLD}── {pod} [{cont}] ctx={state['ctx']} ns={ns} ──{C.RESET}")
        print("  1) 最近N分钟日志(默认5)")
        print("  2) 末尾200行起实时跟踪")
        print("  3) 实时跟踪+关键字高亮")
        print("  4) 最近200行日志")
        print("  5) 运行时环境变量")
        print("  6) Deploy 关键配置")
        print("  7) exec 进入容器")
        print("  8) 重启 pod (删除重建, 需确认)")
        print("  9) 全局搜配置 (env/ConfigMap/Secret/Apollo)")
        print("  c) 切换环境(context)")
        print("  n) 切换 namespace")
        print("  0) 换个 pod   q) 退出工具")
        s = ask(f"{C.BOLD}选择{C.RESET}: ")
        if s is None or s == "q":
            return "quit"
        if s in ("0", "b"):
            return "back"
        acts = {"1": act_logs_since, "2": act_follow, "3": act_follow_hl,
                "4": act_tail, "5": act_env, "7": act_exec}
        if s == "6":
            act_deploy(pod, ns)
        elif s == "8":
            if act_restart(pod, ns):
                return "back"  # 旧 pod 名已失效, 回到 pod 选择层
        elif s == "9":
            act_search_config(pod, cont, ns)
        elif s == "c":
            if act_switch_context(state):
                return "back"  # 环境已变, pod 列表完全不同
        elif s == "n":
            act_switch_ns(state)
            ns = state["ns"]
        elif s in acts:
            acts[s](pod, cont, ns)
        else:
            print(f"{C.YELLOW}无效输入{C.RESET}")


def main():
    ap = argparse.ArgumentParser(description="kubectl 交互式效率工具(只读)")
    ap.add_argument("-n", "--namespace", default=NS_DEFAULT,
                    help=f"命名空间(默认 {NS_DEFAULT})")
    ap.add_argument("keyword", nargs="?", help="pod 关键字, 可省略")
    a = ap.parse_args()
    if not shutil.which("kubectl"):
        print(f"{C.RED}未找到 kubectl, 请先安装并配置 kubeconfig{C.RESET}")
        sys.exit(1)
    state = {"ns": a.namespace, "ctx": get_current_context()}
    if state["ctx"] == "?":
        print(f"{C.RED}✗ kubectl 未读取到任何 kubeconfig, 无法启动{C.RESET}")
        print("  原因: 当前终端缺少 KUBECONFIG 环境变量")
        print("  处理: 重开终端窗口, 或手动执行:")
        print('  export KUBECONFIG="$HOME/.kube/zh-k8s-dev.yaml:$HOME/.kube/zh-k8s-uat.yaml"')
        sys.exit(1)
    print(f"{C.DIM}context={state['ctx']}  ns={state['ns']}{C.RESET}")
    try:
        while True:
            pod = pick_pod(state, a.keyword)
            a.keyword = None
            if pod is None:
                return
            if pod == "":  # 切换了环境, 回主循环重选
                continue
            cont = pick_container(pod, state["ns"])
            if not cont:
                continue
            if pod_menu(pod, cont, state) == "quit":
                return
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
