# Music Assistant companion

The source provider lives in `sendspin_zigbee_visualizer/`. Its directory name must match the manifest domain. It is part of the same Git release as the visualizer. No Python distribution or separate PyPI installation is required.

The provider uses Music Assistant’s connected Home Assistant provider to discover ZHA lights. It exposes a light picker, colour and brightness controls and a **Show pairing code** action. Pairing codes are retrieved only on an explicit action and are absent from normal settings and health responses.

| Listener | Authenticated loopback API |
| --- | --- |
| Visualizer on port 8965 | GET and PATCH `/settings`, GET `/status`, POST `/pairing-code` |
| Companion on port 8966 | GET `/health` and GET `/snapshot` |

The authenticated snapshot includes all discovered ZHA lights so the service can populate the picker. It includes device and endpoint identifiers, manufacturer and cluster information, entity names, supported colour modes, power state, brightness and RGB colour when available. Only selected lights receive lighting commands.

Either container may start first. The visualizer checks the companion every 10 seconds and wakes pending session retries on recovery. A local shared credential authenticates these calls. Music Assistant retains its own Home Assistant credentials.

See the [installation and upgrade guide](../README.md) for the provider mount and release process. The provider runs with Music Assistant’s privileges. Install code only from a publisher you trust.
