#!/bin/bash
# kibana-cli 一键安装脚本 (macOS/Linux)
# 用法: bash install-kibana.sh
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="$HOME/bin/kibana.py"

# 1. 依赖检查 (纯标准库, 仅需 python3)
for dep in python3; do
    if ! command -v "$dep" >/dev/null 2>&1; then
        echo "✗ 缺少依赖: $dep, 请先安装"
        exit 1
    fi
done
echo "✓ 依赖检查通过 (python3)"

# 2. 拷贝脚本到 ~/bin
mkdir -p "$HOME/bin"
cp "$SRC_DIR/kibana.py" "$TARGET"
chmod +x "$TARGET"
echo "✓ 已安装到 $TARGET"

# 3. 按用户登录 shell($SHELL) 写 alias (幂等, 已存在则跳过)
case "${SHELL:-}" in
    *zsh*) RC_FILE="$HOME/.zshrc" ;;
    *)     RC_FILE="$HOME/.bash_profile" ;;
esac
echo "Shell: ${SHELL:-未知}, alias 写入 $RC_FILE"
ALIAS_LINE='alias kb="python3 $HOME/bin/kibana.py"'
if [ -f "$RC_FILE" ] && grep -q 'kibana.py' "$RC_FILE"; then
    echo "✓ alias 已存在于 $RC_FILE, 跳过"
else
    printf '\n# Kibana 日志查询工具\n%s\n' "$ALIAS_LINE" >> "$RC_FILE"
    echo "✓ alias 已写入 $RC_FILE"
fi

# 4. 提示生效方式与首次配置
echo ""
echo "安装完成。当前窗口执行: source $RC_FILE"
echo "或重开终端窗口, 然后直接使用:"
echo "  kb                       # 交互模式"
echo "  kb dev error --last 1h   # dev 环境查含 error 的最近1小时日志"
echo "  kb dev \"error AND pod名\" --json | jq .   # Lucene 多词用引号, JSONL 管道"
echo ""
echo "下一步(首次使用必须): 交互式配置账号密码(凭据只落本机 config.json, 不入git)"
echo "  bash $SRC_DIR/install-kibana.sh 后执行: kb --init"
