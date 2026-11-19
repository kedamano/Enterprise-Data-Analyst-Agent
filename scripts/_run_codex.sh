#!/usr/bin/env bash
# 通用 Codex 派工器：用法 bash _run_codex.sh <prompt文件> <工作目录> <模型> <日志>
set -u
PROMPT_FILE="$1"
WORKDIR="$2"
MODEL="${3:-trae/DeepSeek-V4-Flash}"
LOG="$4"

unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export DSH_GATEWAY_API_KEY="$(cat "$HOME/.dsh/openai-gateway/api-key" 2>/dev/null)"
export CODEX_MODEL="$MODEL"

cd "$WORKDIR" || { echo "cd 失败: $WORKDIR"; exit 1; }
timeout 3000 codex exec --skip-git-repo-check --model "$MODEL" "$(cat "$PROMPT_FILE")" </dev/null
echo "=== CODEX_EXIT=$? MODEL=$MODEL ==="
