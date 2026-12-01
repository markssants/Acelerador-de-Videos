#!/bin/zsh
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

DIR="$(cd "$(dirname "$0")" && pwd)"
python3 "$DIR/encurtar_video.py"

echo ""
read -k 1 "?Pressione qualquer tecla para fechar..."
