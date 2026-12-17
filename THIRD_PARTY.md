# Third-party components

The MIT license covers the project's original source. The project does not
vendor the source or binaries of its package-manager dependencies. Installing
or building the project retrieves separately licensed software; review the
license and notices for the exact versions you use.

- Python dependencies and optional ML libraries: see
  [pyproject.toml](pyproject.toml).
- MCU framework, board platforms and ArduinoJson: see
  [PlatformIO configuration](mcu/platformio.ini) and [MCU guide](mcu/README.md).
- Android SDK/Gradle dependencies: see [Android build configuration](android/app/build.gradle).
- Raspberry Pi OS/Debian packages and optional DisplayLink driver: see
  [local image build documentation](image/README.md).

No prebuilt Raspberry Pi OS images, APKs, or MCU binaries are distributed in
this source release. Anyone redistributing built images or firmware must
review applicable notices, firmware terms and corresponding-source obligations
for included components. This note is not an exhaustive binary SBOM.

The checked-in JSON model parameters are example classifier configurations;
raw training/production images are not included. The legacy machine-specific
control sketch is not distributed.
