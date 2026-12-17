#!/usr/bin/env bash
set -euo pipefail
adb shell wm size 1080x2400
adb shell wm density 420
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard
# Suppress the emulator's first-run immersive hint, not part of the app UI.
adb shell settings put secure immersive_mode_confirmations confirmed
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
adb install -r -t android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
python3 -m small_item_classifier.android_simulator --headless &
server_pid=$!
trap 'adb reverse --remove tcp:8765 || true; kill "$server_pid" 2>/dev/null || true' EXIT
for _ in {1..20}; do
    if curl -fsS -H 'X-SIC-USB: 1' http://127.0.0.1:8765/v1/capabilities >/dev/null; then break; fi
    sleep 0.5
done
adb reverse tcp:8765 tcp:8765
adb shell am instrument -w -r org.smallitem.operator.test/org.smallitem.operator.ShowcaseScreenshot | tee /tmp/showcase-test.txt
grep -q 'INSTRUMENTATION_CODE: -1' /tmp/showcase-test.txt
grep -q 'USB reverse HTTP verified' /tmp/showcase-test.txt
adb pull /sdcard/Android/data/org.smallitem.operator/files/showcase.png android/showcase.png
test -s android/showcase.png
adb pull /sdcard/Android/data/org.smallitem.operator/files/showcase-grid.png android/showcase-grid.png
test -s android/showcase-grid.png
