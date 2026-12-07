#!/bin/bash
# rancher kubeconfig 更新脚本: 重新下载后跑一次即可
# 前置: 新下载的 zh-k8s-dev.yaml / zh-k8s-uat.yaml 放在 ~/Downloads
# 作用: 拷贝到 ~/.kube/ 并裁剪为最小配置 —— 剥离 rancher 管理 API 入口
#       (每个下载文件自带 rancher context/user, 双文件合并时同名首文件胜出,
#        曾导致 UAT 拿到 dev 的 token 而 403), 只留业务集群, 2 环境=2 条记录
set -e
mkdir -p "$HOME/.kube"
for env in dev uat; do
    src="$HOME/Downloads/zh-k8s-$env.yaml"
    dst="$HOME/.kube/zh-k8s-$env.yaml"
    if [ ! -f "$src" ]; then
        echo "✗ 未找到 $src (从 rancher 下载后放到 ~/Downloads)"
        exit 1
    fi
    python3 - "$src" "$dst" "$env" <<'EOF'
import json, subprocess, sys

src, dst, env = sys.argv[1], sys.argv[2], sys.argv[3]
name = f"zh-k8s-{env}"
raw = subprocess.check_output(
    ["kubectl", "config", "view", "--kubeconfig", src, "--flatten", "-o", "json"]
).decode()
cfg = json.loads(raw)
ctx = next(c for c in cfg["contexts"] if c["name"] == name)
cluster = next(c["cluster"] for c in cfg["clusters"] if c["name"] == ctx["context"]["cluster"])
user = next(u["user"] for u in cfg["users"] if u["name"] == ctx["context"]["user"])
out = {
    "apiVersion": "v1",
    "kind": "Config",
    "clusters": [{"name": name, "cluster": cluster}],
    "users": [{"name": name, "user": user}],
    "contexts": [{"name": name,
                  "context": {"cluster": name, "user": name}}],
    "current-context": name,
    "preferences": {},
}
with open(dst, "w") as f:
    json.dump(out, f, indent=2)
EOF
    chmod 600 "$dst"
    echo "✓ $dst 已更新 (token ttl 30天, 过期重新下载后再跑本脚本)"
done
echo ""
echo "当前环境视图:"
KUBECONFIG="$HOME/.kube/zh-k8s-dev.yaml:$HOME/.kube/zh-k8s-uat.yaml" kubectl config get-contexts

# 3. 写 KUBECONFIG 合并视图 (幂等, 按 $SHELL 选配置文件)
case "${SHELL:-}" in
    *zsh*) RC_FILE="$HOME/.zshrc" ;;
    *)     RC_FILE="$HOME/.bash_profile" ;;
esac
KC_LINE='export KUBECONFIG="$HOME/.kube/zh-k8s-dev.yaml:$HOME/.kube/zh-k8s-uat.yaml"'
if grep -q 'zh-k8s-dev.yaml' "$RC_FILE" 2>/dev/null; then
    echo "✓ KUBECONFIG 已存在于 $RC_FILE, 跳过"
else
    printf '\n# 多环境 kubeconfig (ktool)\n%s\n' "$KC_LINE" >> "$RC_FILE"
    echo "✓ KUBECONFIG 已写入 $RC_FILE (重开终端或 source $RC_FILE 生效)"
fi
