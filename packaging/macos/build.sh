#!/bin/bash
# Build a native test app on a Mac. No Developer ID or notarization credentials.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)" == Darwin ]]
work=$(mktemp -d)
# macOS /var points to /private/var. Exercise the normal no-alias DB guard.
work=$(cd "$work" && pwd -P)
export UV_PROJECT_ENVIRONMENT="$work/env"
uv sync --project source --locked --no-dev --extra dev --python 3.14
python="$work/env/bin/python"
export NEXT_TELEMETRY_DISABLED=1
npm --prefix web ci
npm --prefix web run build
name="KOMI Report V5.3"
"$python" -m PyInstaller --windowed --onedir --noupx --name "$name" \
  --specpath "$work" --distpath "$work/dist" --workpath "$work/build" \
  --osx-bundle-identifier com.komiminolta.komireportv53 --icon "$PWD/source/Logo.icns" \
  --collect-submodules pysnmp --collect-submodules uvicorn \
  --hidden-import web_api --hidden-import tools.check_parser \
  --runtime-hook "$PWD/source/runtime_hooks/no_bytecode.py" \
  --add-data "$PWD/source/logo.png":. --add-data "$PWD/source/Logo.ico":. \
  --add-data "$PWD/source/tools/default_profiles.json":tools \
  --add-data "$PWD/source/services/upgrade_baseline_catalog.json":services \
  --exclude-module pytest --exclude-module tkinter source/app.py
bundle="$work/dist/$name.app"
content="$bundle/Contents"
seed="$content/Resources/web-runtime-seed"
mkdir -p "$content/Frameworks/node-runtime" "$seed/.next" "$content/Resources/web/public"
cp -R web/public/fonts "$content/Resources/web/public/"
cp -L "$(command -v node)" "$content/Frameworks/node-runtime/node"
rsync -a --exclude='.env*' --exclude='*.key' --exclude='*.pfx' --exclude='*.db' --exclude='*.map' web/.next/standalone/ "$seed/"
cp -R web/.next/static "$seed/.next/"
cp -R web/public "$seed/"
cp web/server.mjs "$seed/"
ln -s ../Resources/web-runtime-seed "$content/Frameworks/web-runtime-seed"
test -f "$seed/.next/BUILD_ID"
test -f "$seed/server.js"
"$content/Frameworks/node-runtime/node" --version
version=$("$python" -c "import sys;sys.path.insert(0,'source');from komi_version import APP_VERSION;print(APP_VERSION)")
plutil -replace CFBundleShortVersionString -string "$version" "$content/Info.plist"
plutil -replace CFBundleVersion -string "$version" "$content/Info.plist"
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
export KOMI_V53_APP_HOME="$work/profile" KOMI_DISCOVERY_DISABLED=1
mkdir -p "$KOMI_V53_APP_HOME"
export KOMI_V53_DB_PATH="$KOMI_V53_APP_HOME/test.db"
export KOMI_V53_RUNTIME_CONFIG="$KOMI_V53_APP_HOME/runtime.toml" KOMI_V53_LOG_DIR="$KOMI_V53_APP_HOME/logs"
"$content/MacOS/$name" --smoke-test
"$python" -c 'import json,sys; assert json.load(open(sys.argv[1]))["version"] == sys.argv[2]' "$work/profile/test.edition-smoke.json" "$version"
mkdir -p dist
ditto -c -k --keepParent "$bundle" "dist/KOMI_Report_$version-macOS-$(uname -m).zip"
