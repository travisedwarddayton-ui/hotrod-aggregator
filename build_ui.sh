#!/bin/bash
# Canonical Flutter web build for the V Rides dashboard. ALWAYS use this — a plain `flutter build web`
# drops the --dart-define and the app falls back to "/api" (no nginx proxy exists) → the UI shows
# "Cannot reach API at /api". The bind-mount (build/web -> hotrod-ui nginx) deploys it in place; no
# container restart needed. Browser holding an older build needs ONE hard refresh (Ctrl/Cmd+Shift+R).
set -euo pipefail
cd "$(dirname "$0")/flutter_client"
export PATH="$PATH:$HOME/flutter-sdk/bin"
flutter build web --dart-define=API=http://localhost:8077 --release --pwa-strategy=none "$@"
echo "✓ built -> flutter_client/build/web (served live by hotrod-ui on :8091)"
