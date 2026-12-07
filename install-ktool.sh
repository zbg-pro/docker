#!/bin/bash
# ktool 一键安装脚本 (macOS/Linux)
# 用法: bash install-ktool.sh

# 过期后，重新下载rancher文件，然后bash /Users/zhangling/IdeaProjects/vfund/docker/update-kubeconfig.sh
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="$HOME/bin/ktool.py"

# 1. 依赖检查
for dep in python3 kubectl; do
    if ! command -v "$dep" >/dev/null 2>&1; then
        echo "✗ 缺少依赖: $dep, 请先安装"
        exit 1
    fi
done
echo "✓ 依赖检查通过 (python3, kubectl)"

# 2. 拷贝脚本到 ~/bin
mkdir -p "$HOME/bin"
cp "$SRC_DIR/ktool.py" "$TARGET"
chmod +x "$TARGET"
echo "✓ 已安装到 $TARGET"

# 3. 按用户登录 shell($SHELL, 不受执行解释器影响)写 alias (幂等, 已存在则跳过)
case "${SHELL:-}" in
    *zsh*) RC_FILE="$HOME/.zshrc" ;;
    *)     RC_FILE="$HOME/.bash_profile" ;;
esac
echo "Shell: ${SHELL:-未知}, alias 写入 $RC_FILE"
ALIAS_LINE='alias kt="python3 $HOME/bin/ktool.py"'
if [ -f "$RC_FILE" ] && grep -q 'ktool.py' "$RC_FILE"; then
    echo "✓ alias 已存在于 $RC_FILE, 跳过"
else
    printf '\n# kubectl 交互式日志工具\n%s\n' "$ALIAS_LINE" >> "$RC_FILE"
    echo "✓ alias 已写入 $RC_FILE"
fi

# 4. 提示生效方式
echo ""
echo "安装完成。当前窗口执行: source $RC_FILE"
echo "或重开终端窗口, 然后直接使用:"
echo "  kt            # 交互模式"
echo "  kt trade      # 带 pod 关键字"
echo "  kt -n 其他ns   # 临时换 namespace"
echo ""
echo "下一步(首次使用必须): 配置集群凭证"
echo "  1) 从 rancher(dev / uat)分别下载 kubeconfig 到 ~/Downloads"
echo "     文件名: zh-k8s-dev.yaml / zh-k8s-uat.yaml"
echo "  2) 执行: bash $(dirname "$0")/update-kubeconfig.sh"
echo "  前置依赖: 本机已安装 python3 和 kubectl (brew install kubectl)"
