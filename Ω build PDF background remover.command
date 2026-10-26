#!/usr/bin/env bash
# Builds "PDF Background Remover.app" into dist/ with PyInstaller.
cd "$(dirname "$0")" || exit 1
# Finder-launched shells may lack Homebrew's and uv's PATH.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

APP="dist/PDF Background Remover.app"
PLIST="$APP/Contents/Info.plist"

build() {
  uv sync --quiet || return 1
  # PyMuPDF 2.0 imports its layout model (onnxruntime, ~125 MB) if it can;
  # the app never uses it, and the frozen copy lacks its data files and
  # crashes at start. Excluded, the import fails and PyMuPDF skips it.
  # Run the module, not .venv/bin/pyinstaller: its shebang breaks when the
  # project folder is moved or renamed.
  .venv/bin/python -m PyInstaller --windowed --noconfirm --log-level WARN \
    --name "PDF Background Remover" \
    --osx-bundle-identifier ch.chatchavan.pdf-background-remover \
    --exclude-module pymupdf.layout --exclude-module pymupdf4llm --exclude-module onnxruntime \
    main.py || return 1
  # Accept PDFs dropped on the Dock icon and offer the app in "Open With".
  plutil -insert CFBundleDocumentTypes -json '[{
      "CFBundleTypeName": "PDF document",
      "CFBundleTypeRole": "Viewer",
      "LSHandlerRank": "Alternate",
      "LSItemContentTypes": ["com.adobe.pdf"]
    }]' "$PLIST" || return 1
  codesign --force --deep --sign - "$APP" || return 1
}

if build; then
  echo
  echo "Done: $APP"
  echo "To install: drag it to /Applications (replace the old copy)."
  open dist
  status=0
else
  echo
  echo "Build FAILED (see the messages above)."
  status=1
fi
exit $status
