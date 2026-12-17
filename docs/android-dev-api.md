# Android development appliance API (v1.1)

Deploy this Pi release once, then iterate on Android without touching Pi code
when the existing contract suffices. The Pi stays authoritative for all actual
sorting; Android is a replaceable client. All routes require the existing
bearer token and direct Ethernet peer, or trusted loopback USB with the fixed non-secret header. Development endpoints are disabled
unless the gateway starts with --enable-dev. Existing /v1/state, /v1/preview,
/v1/history/{image} and /v1/control remain compatible.

## One-time installation on the existing Pi image

Use the normal offline deployment workflow at an idle point with motors disabled.
From the development checkout:

    git fetch origin
    git switch --detach origin/feature/android-operator-showcase
    python3 scripts/deploy-pi-ssh.py pi@10.77.0.2 --no-pull --ack-idle
    scp image/rootfs-overlay/etc/systemd/system/sic-android-gateway.service pi@10.77.0.2:/tmp/sic-android-gateway.service

On the Pi, stop any manually started gateway first. Then:

    sudo install -d -o classifier -g classifier -m 0750 /var/lib/small-item-classifier/android-dev
    sudo install -m 0644 /tmp/sic-android-gateway.service /etc/systemd/system/sic-android-gateway.service
    sudo sh -c 'umask 077; if [ ! -e /etc/small-item-classifier/android-gateway.env ]; then printf "SIC_ANDROID_TOKEN=%s\n" "$(python3 -c "import secrets; print(secrets.token_hex(32))")" > /etc/small-item-classifier/android-gateway.env; fi'
    sudo systemctl daemon-reload
    sudo systemctl enable --now sic-android-gateway
    sudo systemctl status sic-android-gateway --no-pager
    sudo cat /etc/small-item-classifier/android-gateway.env

Enter the token in the Android app for Ethernet only. Direct USB connects without a token. Do not commit or share the Ethernet token. The systemd
unit is not automatically enabled by an image build or an app update.
It runs as classifier, with no hardware device access, read-only system
and dataset paths, and writes limited to its own staging directory.
A future classifier release deployment requires restarting the gateway to
pick up its updated Python package. For phone-only iterations no restart
is necessary. Disable with sudo systemctl disable --now sic-android-gateway.

The gateway supports both Ethernet (10.77.0.2:8765, peer 10.77.0.1) and direct USB ADB reverse (127.0.0.1:8765). See [Android transports](android-transports.md) for USB setup. Ethernet is assumed physically isolated and uses cleartext HTTP. The token is not encryption. Do not expose
the port to a shared network; no internet routing or port forwarding.
The gateway is not a root administration API or safety controller.

## API discovery and operation

Headers: `Authorization: Bearer TOKEN` (Ethernet) or `X-SIC-USB: 1` (trusted loopback USB when enabled). Any local process or app with access to the reverse mapping can issue USB requests; the header is not a credential. JSON request and response bodies except
file/image downloads. Query values must be URL-encoded. Use GET /v1/capabilities
first; development_api is false if disabled. GET /v1/dev/schema advertises
routes, control action field names, backend support and limits. Treat missing
capabilities as unavailable. Existing runtime command responses have an ok
boolean and optional error; on transport timeout, read state before retrying
any mutation. Do not automatically retry control commands.

| GET endpoint | Purpose |
|---|---|
| /v1/capabilities | API version, runtime action discovery, development support |
| /v1/dev/schema | Supported routes, command fields, limits |
| /v1/dev/health | Readiness, stale runtime detection, boot ID, active profile digest, CPU load, thermal reading when available, disk free, preview/socket age |
| /v1/dev/events | Last 128 sanitized gateway events, action/result/latency only |
| /v1/dev/timing | Recent sort count, rejects, min/mean/max inference and response latency |
| /v1/dev/snapshot | Structured health, runtime state, gateway event bundle; useful for bug reports |
| /v1/dev/active | Current full profile |
| /v1/dev/presets | Names of bundled strict/generous presets |
| /v1/dev/profiles | Saved staging profile inventory |
| /v1/dev/models | Uploaded model inventory |
| /v1/dev/datasets | Dataset directory browser |
| /v1/dev/file?root=datasets&path=injection/1/sample.png | Download approved artifact (8 MiB max); root also profiles or models |
| /v1/dev/raw-preview | Unannotated latest camera JPEG, rejects stale frames |
| /v1/dev/fixture | Synthetic 24-result state for frontend development, no running classifier needed |
| /v1/dev/fixture-image?index=0 | Synthetic JPEG, index 0–23 |

Inventory endpoints support path (relative subdirectory) and offset (next_offset
from previous page, at most 200 scanned entries/page). Pagination is best-effort
under concurrent directory mutation; refresh if files change. Download paths
must be regular permitted files under explicit roots, no symlinks or traversal.
No arbitrary host file reads. Dataset writes still go through existing capture
and annotation commands; no remote deletion or unrestricted file writes.

| POST endpoint | JSON body and behavior |
|---|---|
| /v1/dev/validate-profile | {"profile": {...}}; normalized profile and class_map_changed; no activation, structural validation only |
| /v1/dev/stage-preset | {"name":"..."}; stage bundled preset against actual camera and serial bindings |
| /v1/dev/save-profile | {"name":"version.json","profile":{...}}; immutable named saved draft |
| /v1/dev/upload-model | {"model":{...}}; stage classical JSON up to 2 MiB, content-addressed; returns model path and SHA-256, not yet validated for inference |
| /v1/dev/replay | {"source":"preview","profile":{...}} or {"source":"dataset","path":"...","profile":{...}}; optional profile defaults to active; HSV backends only; returns predicted class, score, details, latency, transmitted:false, applied:false |

For model activation, explicitly set backend, model path and model_sha256 in
a matching staged profile with correct classes and training crop. The runtime
validates and loads the model on apply; upload alone does not establish model
validity. New model paths must be in staging/bundled roots; changed remote
VLM endpoints require local administration. Model staging is capped at 64 MiB
and fewer than 256 files per directory. Profiles do not become startup config.
ONNX transfer, training on Pi, kernel/service restart, firmware updates and
arbitrary commands remain local SSH/admin tasks.

Replay runs in the separate low-priority gateway process, with no camera,
UART or SPI ownership. It does not create a real MCU request, send a class,
consume an injection or mutate the profile. At most one replay per two
seconds; only the three HSV backends, and bounded image transfer. Timing
measures inference only, not mechanical sorting. Do not benchmark during
critical operation. Synthetic fixture images/results are not actual
classifications. The fixture is an explicit alternative source, not a mode
switch. An emulator/Android app can use it when Pi hardware is unavailable
but the gateway is running; the existing emulator instrumentation also
works without the Pi.

## Commissioning and constraints

Run the Python CI and native APK checks. On hardware verify gateway starts
after a reboot, auth rejection and direct Ethernet access, profile validation
and readback, dataset navigation/download, preset selection, model staging
with digest, and replay against known images. Test actual sort and heartbeat
latency with motors disconnected before enabling operation. Verify the
gateway does not have hardware device access. Gateway events are volatile
and do not include raw system journal contents or secrets; use SSH for raw
system logs. No privileged shell, systemd restart, package install, or OS
update is exposed remotely. A missing API is a future Pi release requirement,
not a reason to add arbitrary remote code execution.
