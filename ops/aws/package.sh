#!/usr/bin/env bash
# Run from the root of a clean Linux checkout using Node 24.
set -euo pipefail
test "$(node -p 'process.versions.node.split(".")[0]')" = 24
test ! -e .env
test ! -e candidate
npm ci --ignore-scripts --omit=dev --no-audit --no-fund
# The lockfile pins the usfm-js source. Build its missing entry without dependency lifecycle scripts.
npm exec --yes --package=esbuild@0.28.2 -- esbuild node_modules/usfm-js/src/index.js --bundle --platform=node --outfile=node_modules/usfm-js/lib/index.js
python3 ops/aws/pack.py
