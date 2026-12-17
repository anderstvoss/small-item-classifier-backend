# Source release readiness

This is a clean source-only release of the classifier backend, not the
original project's Git history or a validated binary appliance distribution.

## Publication assessment

| Item | Disposition |
| --- | --- |
| Git history, releases, old Actions logs/artifacts | Excluded by creating the repository from one new root commit |
| Credentials, personal data and binary artifacts | Source-wide pattern and file-type checks: no recognizable live secrets, personal email addresses, or prebuilt binaries. One deliberate invalid URL credential fixture in an updater test. |
| Original source license | MIT; contributor permission confirmed by the project owner |
| Machine-specific MCU control sketch | Excluded; original classifier UART commissioning examples retained |
| Dependencies | Source dependency declarations retained; third-party packages and optional firmware/OS downloads are separately licensed. No claim of binary redistribution compliance. |
| Security | Explicit isolated-network and USB trust assumptions and optional remote VLM data transfer documented in SECURITY.md |
| Private repository-specific references | Updater defaults and clone examples point to this repository; historical validation records identified as such |
| Raw captures and model provenance | Raw image datasets excluded; example JSON model artifacts retained |
| CI | Hosted runners; read-only workflow token permissions; no image publishing |
| GitHub settings | Enable secret scanning, dependency alerts, and appropriate branch protection before or after publication as available |

## Checks conducted on the sanitized source

- Python source compilation, JSON/YAML parsing, shell syntax checks,
  relative Markdown link checks and hardware wiring generation check passed.
- Native C++ power GPIO interlock and wake/shutdown simulation passed.
- Source credential patterns checked (GitHub/API keys, private keys,
  cloud keys, password hashes, authentication URLs and known personal identifiers).
  No live credentials identified. This is not a forensic secret-scanning guarantee.
- Full Python tests, Arduino/PlatformIO compilation, Android builds, dependency
  vulnerability scans and physical hardware testing are still required to
  validate this exact revision. The preparation environment lacks test and
  hardware dependencies; source validation does not establish sorting accuracy.

## Distribution policy

Publish source under MIT. Do not upload historical images, firmware binaries,
or APKs without reconfirming the applicable licenses, corresponding source
requirements, sensitive content and build provenance. Users may build locally.
CI runs on the new history and does not re-import old artifacts.

The remaining mandatory operational step is to inspect the new repository's
CI and secret alerts and verify no sensitive material was introduced before
changing visibility. Runtime and hardware validation are separate from source
publication.
