#!/usr/bin/env bash
# web/vendor/ui.js 다시 묶기 — React·Motion·htm·구글 공식 A2UI 렌더러를 한 파일로(보드가 인터넷 CDN 에 안 기대게, 12-08 #478 Q6 섞기).
# 판을 바꾸면 여기 숫자만 고치고 다시 돌린다. 설치 스크립트는 안 돌린다(--ignore-scripts).
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd); tmp=$(mktemp -d)
cp "$here/tools/vendor-entry.js" "$tmp/entry.js"; cd "$tmp"; echo '{"private":true,"type":"module"}' > package.json
npm install --ignore-scripts --no-audit --no-fund --silent react@18.3.1 react-dom@18.3.1 framer-motion@11.11.17 htm@3.1.1 \
  @a2ui/react@0.17.0 @a2ui/web_core@0.17.0 zod@3.25.76 esbuild@0.24.0
./node_modules/@esbuild/linux-x64/bin/esbuild entry.js --bundle --format=esm --minify --target=es2020 \
  --define:process.env.NODE_ENV='"production"' --legal-comments=eof --outfile="$here/web/vendor/ui.js" --log-level=warning
sha256sum "$here/web/vendor/ui.js"
