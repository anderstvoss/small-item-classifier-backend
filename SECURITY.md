# Security assumptions

This project is experimental software for a supervised, isolated Raspberry Pi
sorting appliance. It is not designed for exposure to the internet or other
untrusted networks. The MCU owns actuator control; test with the mechanism
idle or disconnected before commissioning, changing profiles, or updating.

- The default Android USB transport is HTTP over authorized ADB reverse,
  not application-level authentication. Any local process/app that can access
  the reverse mapping can issue commands. Use a dedicated trusted phone and Pi;
  do not expose ADB or gateway ports over a network.
- Ethernet mode restricts the peer and requires a locally provisioned bearer
  token, but is unencrypted. Only use a physically isolated direct link.
- Credential-free SSH and unrestricted passwordless sudo are explicit
  development-only options. Prefer key authentication and least privilege.
- Store secrets and provisioning data outside Git. Never share live logs or
  appliance images without checking them for personal data and credentials.
- The remote VLM backend is opt-in and may transmit camera frames externally.
- Install and update only from a trusted revision; verify the mechanism is
  safely idle before applying updates.

See [Android transports](docs/android-transports.md),
[remote access](docs/remote-access.md), and [offline deployment](docs/offline-ssh-deploy.md).
Report suspected vulnerabilities privately to the maintainer rather than in a
public issue containing credentials or exploit details.
