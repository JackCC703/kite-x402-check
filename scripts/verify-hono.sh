#!/usr/bin/env bash
# Build the exact integration baseline in a disposable checkout.
set -euo pipefail

if (( $# != 0 )); then
  echo "Usage: bash scripts/verify-hono.sh" >&2
  exit 2
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
revision=0e56ec24ac58aad3256f92fbb45a168f65a1355a
upstream=https://github.com/BrKDDD/kite-x402-hono.git
for tool in git node npm python3; do
  if ! command -v "$tool" >/dev/null; then
    printf 'Required executable not found: %s\n' "$tool" >&2
    exit 1
  fi
done

work=$(mktemp -d "${TMPDIR:-/tmp}/kite-hono.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
work=$(cd -- "$work" && pwd -P)
mkdir "$work/tmp"
export TMPDIR="$work/tmp"
export npm_config_cache="$work/npm-cache"
export NODE_COMPILE_CACHE="$work/node-compile-cache"
git init -q "$work/gateway"
git -C "$work/gateway" fetch -q --depth=1 "$upstream" "$revision"
git -C "$work/gateway" checkout -q --detach FETCH_HEAD
if [[ $(git -C "$work/gateway" rev-parse HEAD) != "$revision" ]]; then
  echo "Unexpected Hono revision; refusing to run the integration." >&2
  exit 1
fi

(
  cd "$work/gateway"
  npm ci --ignore-scripts --no-audit --no-fund
  npm run build
)

dist="$work/gateway/dist/index.js"
if [[ ! -s "$dist" ]]; then
  printf 'Build did not create dist/index.js at Hono revision %s\n' "$revision" >&2
  exit 1
fi

cd "$root"
printf 'Running full test suite with Hono %s\n' "$revision"
PYTHONDONTWRITEBYTECODE=1 KITE_HONO_DIST="$dist" python3 -m unittest -v
