# Pre-profile hardening audit (2026-12-01)

Historical development baseline: v0.2.0, prior to the source-only release. Baseline Python and MCU CI reported success. This is a partial static audit, not hardware or full integration certification.

## Verified source findings and changes

- Full configuration envelopes bypassed the machine-configuration validation on import. Share validation across cold and live paths, including basic serial, class, ROI and HSV settings. No wire or profile schema change.
- Runtime changed injection class IDs before attempting lighting application; a failed lighting apply could leave injection IDs inconsistent with the active classifier. Preflight class updates without mutation, commit after lighting succeeds.
- GUI exports TOML but runtime startup parsed JSON only. Share bounded JSON/TOML loading between GUI and runtime, preserving the existing null encoding.
- ONNX NaN/Infinity output could select a class because NaN fails the confidence threshold comparison. Return reject with an explicit diagnostic; validate confidence threshold.
- New regressions cover malformed full profiles, preflight isolation, TOML startup loading and nonfinite neural output. CI must run on the proposed revision.

## Feature inventory and remaining gates

| Area | Assessment / remaining validation |
|---|---|
| Whole-crop HSV | Runtime dispatch crops non-localized classifiers; test actual frame/ROI combinations. |
| Localized / auto-object HSV | Source confirms ordered matching, connected-component union and separate no-valid-object/multiple-object outcomes (both 0). Touching objects and unmatched colors remain limitations of hue-only segmentation. Test representative physical images. |
| Profiles | Shared basic validation in this PR. Remaining: backend-specific validation, actual camera geometry, persistence/restart, model and routing consistency, failed apply tests. |
| Injection | Fixed output, queue, timeout and capture paths exist. Test actual operator GUI keyboard behavior, throughput, queue exhaustion and timeout/recovery on ESP32. |
| Production | Bounded metadata and asynchronous thumbnail queue exist. Test dropped thumbnails, latency, memory and long-run stability. |
| Training | Operator-verified and pending image flows exist. Continuous capture is unlabeled. Audit model provenance, grouped splits, export and Pi inference separately. |
| UART | ASCII digit 0–9; P/K readiness, C classification, E error. No transaction IDs in byte mode. Do not change MCU contract in this PR. |
| Deployment | Image, offline deploy, updater, systemd and CI exist; not independently built or booted in this pass. |

## Profile authoring gates

1. Confirm class ID/label mapping and firmware destinations; 0 is reject.
2. Verify crop and illumination on the actual camera frame.
3. Replay representative single-, zero-, multi-object and ambiguous-color images; check expected output and reject reasons.
4. Verify profile import/export, apply, rollback and restart behavior.
5. Run Python, GUI and MCU CI on the exact final revision; hardware smoke and sustained sorting/capture run required before production readiness.

No full stack test execution or hardware access in this audit. This is a static review and targeted hardening series, not a full hardware or release certification.

## Second-pass review and fixed integration constraint

The operator confirmed that deployed firmware is functionally P5 and that the MCU protocol is frozen indefinitely. P5 itself was not located in the accessible main tree or project file search; the machine-specific sketch is excluded from this source release. Do not change MCU firmware, UART framing, baud, commands, class digits, reject/error meanings or timeout defaults to accommodate classifier changes. The existing byte path is P -> K/E, C -> ASCII 0–9/E, no unsolicited heartbeat. Normal transactions and the existing injection timeout are preserved. Pi-side handling of faults is permitted. The legacy JSON interface remains separate and unchanged.

### Implemented changes beyond the initial pass

| Area | Changes / static assessment |
|---|---|
| Configuration and activation | Extend localized HSV geometry, morphology, center, threshold and per-rule validation; reject contradictions between full and routed profiles on cold import; resolve relative model paths from profile directory. Validate delivered RGB geometry before startup READY and candidate apply, without expensive or remote inference. Preserve current active classifier on failed validation. |
| Pi UART fault containment | An overlapping C while an injection is pending still returns E, but invalidates the old request so its digit cannot arrive afterward. Failed injection capture clears pending state. Bookkeeping/thumbnail errors after a committed response cannot produce a second UART reply. No new wire command, class or timeout. |
| Local control | Bound total request-receive time to 0.2 s; reject invalid/oversized local response serialization without crashing the runtime. |
| Camera and lighting | Release partially opened CSI camera on initialization failure; maintain service-owned lighting and preflight before mutation. SPI transfer acknowledgement is not optical verification. |
| GUI | Confirm before discarding unsaved staged edits, refresh applied signature, synchronize displayed execution mode, clear stale or unavailable camera images. Existing Return-to-queue, retained selection, fixed class, FIFO/LIFO and production views remain. |
| Data collection | Continuous frames remain full-resolution and unlabeled; operator-verified annotations require physical item IDs. Bounded background writer reserves 256 MiB of filesystem space plus estimated frame overhead before new capture writes. Low-space failures are reported through existing counters; capture may resume when free space returns. |
| Training and inference | Group-disjoint holdout and CV audited; exported models now carry SHA-256 and reference-frame metadata, verify matching artifacts at activation, and refuse overwriting prior training output. Legacy artifacts without digests remain supported but lack this evidence. Reject incompatible ONNX input/output metadata at initialization. Nonfinite logits reject rather than choose a class. |
| Replay benchmark | Use exact runtime classifier dispatch rather than double-cropping auto-object HSV. Accept JSON/TOML profiles and explicit _reject folders; report wrong positive class rate and reject reasons. |
| Production history | Each sort-response row records profile configuration fingerprint. Metadata/thumbnail queues remain bounded and volatile. This is history of classifier responses, not evidence of physical sorting success. |
| Deployment | Offline SSH bundle digests, wheel checks, systemd launch/health and updater journal reviewed. Keep transaction journal on failed rollback; remove current pointer when first activation fails. No actual privileged build or update performed. |

### Source-level conclusions and remaining limitations

- Whole-crop HSV, localized HSV and auto-object HSV are viable for profile tuning. Hue is circular OpenCV 0–179. Auto-object union masks can merge touching items or split differently colored regions; unmatched-color items may be missed. Both zero and multiple qualifying components return 0 with different diagnostic reasons. Validate representative objects and backgrounds.
- The frozen byte interface has no transaction IDs. A response arriving after the MCU has abandoned its request cannot reliably be identified as stale by the Pi. Do not infer new MCU recovery behavior or adjust timeouts without physical verification. Avoid issuing overlapping requests during normal use. The 512-byte legacy JSON status path can exceed its limit if full sort history is included; it is not used by the fixed P5 byte interface and was deliberately left unchanged.
- Remote VLM is opt-in, experimental and nondeterministic. Its configured timeout can exceed systemd's 10 s watchdog. No external calls were made. Keep it out of time-critical sorting.
- Classical models and neural models require fresh physical test objects, negative examples and measured wrong-route/reject rates. Group splitting avoids leakage by declared object ID but cannot detect an incorrectly reused or relabeled ID. Model fingerprint is integrity evidence, not a signature or proof of accuracy. Neural execution and ONNX Runtime installation on actual Pi are not verified.
- Continuous capture is not a labeled training set. Queued/fixed classes are not independent ground truth; review pending examples manually. Separate datasets are required when capture profile changes. No automatic conversion of continuous captures into labeled records is implemented.
- Live apply remains deliberately nonpersistent. Save validated profiles independently, then explicitly set the intended startup --profile in the service configuration when ready. Do not confuse staged, saved, applied or boot-selected states. Existing GUI commands besides LED work are synchronous; a slow model load/settling can exceed the GUI's 3 s command timeout. Reconcile active state before retrying uncertain commands.
- Lighting rollback is best effort; SPI success does not establish illumination or physical power. Camera geometry checks do not establish optical calibration or actual classify latency.
- The backend does not define or validate the installed firmware’s physical destination table. Logical routing profiles do not reprogram frozen firmware.
- No actual camera, Pi, MCU, motor, SPI or SD card available; no independent local runtime or privileged build was executed in this session. Source review covers the core paths, not every line of the repository.

### Recommended profile qualification workflow

1. Retain the known working machine YAML and fixed class-code mapping. Save a separate candidate profile; do not change firmware.
2. In Developer mode, set illumination and crop. Inspect actual hue statistics and class decisions; collect full-frame images under known capture conditions.
3. Create a held-out folder-based fixture set with one folder per existing class label plus _reject for empty, multiple-object and ambiguous frames. Do not reuse the tuning set as the final test set.
4. Run from repository root:

   `python tools/benchmark_dataset.py ./fixtures --config configs/sprinkles.yaml --profile ./candidate.json --report ./candidate-report.json --previews ./candidate-errors`

   Omit --profile to test machine YAML. Record wrong positive class rate, reject rate, per-class confusion, rejection reasons and p95 inference time. Choose thresholds based on physical sorting requirements rather than arbitrary universal accuracy limits.
5. Save and apply the candidate only when sorter idle. Confirm actual applied profile and crop; use known objects in Developer, then Injectable, then Automated. Retain last known-good profile separately.
6. For model training, use a new/empty export directory and distinct physical object IDs. Keep the model, adjacent profile, metrics and split evidence together; do not overwrite a deployed model.
7. Before deployment, run all CI on the exact final revision and do hardware smoke/long-run tests. Verify camera, optical consistency, P5 byte communication, storage capacity and physical sort destinations. CI cannot substitute for those checks.

CI note: all Python and operator GUI suites succeeded at `afc5bbe` after the Pi-only fault containment and storage changes. Earlier intermediate CI failures were caused by a mocked invalid camera frame, geometry diagnostic wording and an accidentally removed internal preflight; corrected before subsequent passing runs. Model-integrity changes at `efb53eb` require their own CI results. No release bump or merge is included.
