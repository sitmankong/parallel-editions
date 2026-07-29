#!/bin/zsh
set -euo pipefail

TARGET="${1:-core}"
if [[ "$TARGET" != "core" && "$TARGET" != "aligner" && "$TARGET" != "full" ]]; then
  echo "usage: $0 [core|aligner|full]" >&2
  exit 2
fi

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
VERSION="0.1.0"
ARCH="$(uname -m)"
cd "$PROJECT_ROOT"

"$PYTHON_BIN" packaging/stage_assets.py

if [[ "$TARGET" == "core" || "$TARGET" == "full" ]]; then
  "$PYTHON_BIN" -m PyInstaller --clean --noconfirm packaging/pyinstaller/core.spec
fi
if [[ "$TARGET" == "aligner" || "$TARGET" == "full" ]]; then
  "$PYTHON_BIN" -m PyInstaller --clean --noconfirm packaging/pyinstaller/aligner.spec
fi

if [[ "$TARGET" == "aligner" ]]; then
  mkdir -p dist/packages
  tar -C dist -czf "dist/packages/ParallelEditionsAligner-${VERSION}-macos-${ARCH}.tar.gz" \
    ParallelEditionsAligner
  exit 0
fi

APP_PATH="$PROJECT_ROOT/dist/Parallel Editions.app"
if [[ "$TARGET" == "full" ]]; then
  mkdir -p "$APP_PATH/Contents/Resources/engine"
  ditto "$PROJECT_ROOT/dist/ParallelEditionsAligner" \
    "$APP_PATH/Contents/Resources/engine"
fi

if [[ -n "${APPLE_SIGN_IDENTITY:-}" ]]; then
  codesign --force --deep --options runtime --timestamp \
    --sign "$APPLE_SIGN_IDENTITY" "$APP_PATH"
elif [[ "$TARGET" == "full" ]]; then
  # Embedding the sidecar changes the ad-hoc seal created by PyInstaller.
  # Re-seal local smoke builds even when no Developer ID is configured.
  codesign --force --deep --sign - "$APP_PATH"
fi

DMG_STAGE="$PROJECT_ROOT/build/dmg-staging"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
ditto "$APP_PATH" "$DMG_STAGE/Parallel Editions.app"
ln -s /Applications "$DMG_STAGE/Applications"
mkdir -p "$PROJECT_ROOT/dist/packages"
SUFFIX="core"
[[ "$TARGET" == "full" ]] && SUFFIX="full"
DMG_PATH="$PROJECT_ROOT/dist/packages/ParallelEditions-${VERSION}-macos-${ARCH}-${SUFFIX}.dmg"
rm -f "$DMG_PATH"
hdiutil create -volname "Parallel Editions" -srcfolder "$DMG_STAGE" \
  -ov -format UDZO "$DMG_PATH"

if [[ -n "${APPLE_NOTARY_PROFILE:-}" ]]; then
  xcrun notarytool submit "$DMG_PATH" \
    --keychain-profile "$APPLE_NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG_PATH"
fi

echo "Created $DMG_PATH"
