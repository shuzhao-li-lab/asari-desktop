#!/bin/bash
# Build "Asari Desktop.app" and a .dmg for the current Mac's architecture.
# Run from the project root:  packaging/build_mac.sh
# Signing/notarization (needed for distribution outside your own machines) is noted at the end.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=.venv/bin/python
VERSION=$($PY -c "import asari_desktop; print(asari_desktop.__version__)")
ARCH=$(uname -m)

$PY packaging/make_icons.py
$PY -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/asari_desktop.spec

APP="dist/Asari Desktop.app"
DMG="dist/AsariDesktop-${VERSION}-macos-${ARCH}.dmg"
STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "Asari Desktop" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"

echo
du -sh "$APP" "$DMG"
cat <<'EOF'

To distribute to other Macs, sign and notarize (requires an Apple Developer ID):
  codesign --deep --force --options runtime --sign "Developer ID Application: <Name> (<TEAMID>)" "dist/Asari Desktop.app"
  xcrun notarytool submit dist/AsariDesktop-*.dmg --keychain-profile <profile> --wait
  xcrun stapler staple dist/AsariDesktop-*.dmg
EOF
