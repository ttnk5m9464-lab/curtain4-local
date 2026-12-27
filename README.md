# Curtain 4 Local (2025 backport)

**Experimental, unofficial custom integration for Home Assistant Container 2025.12.2.** Designed for compatible SwitchBot Curtain 4 / Curtain Track 4 U-rail motors controlled locally via a connection-capable Home Assistant Bluetooth adapter or ESPHome Bluetooth proxy. Tested with mocked/unit fixtures on HA 2025.12.2, not with physical motors. Do not install on a critical installation or use unattended automations until a supervised hardware test succeeds.

## Features
- Existing calibrated single motor or existing two-motor pair, without re-pairing.
- For a validated pair, separate group, primary and secondary covers. Identify actual left/right at the device and rename the entities; primary does not necessarily mean left.
- Each cover supports open, close, stop, position (0..100), and a local mode selector (default, standard, quietdrift, silent).
- A single BLE controller per enrolled master. Read-only chain validation before every group/individual movement; reject a mismatched chain or unconfirmed secondary motor. No optimistic position updates. The group position is the average of both actual advertisements; individual positions are also exposed.
- An explicit-speed action, curtain4_local.move, accepts exactly one cover entity. See scene_scripts_example.yaml for optional scene-like scripts. Do not add a combined cover and its children to the same scene.
- The existing built-in SwitchBot Bluetooth integration and its pinned PySwitchbot dependency are not modified.

## Install via HACS (custom repository)
1. Back up HA and keep a local copy and restore key. Do not change the existing HA version for this experiment.
2. HACS → ⋮ → Custom repositories → enter the URL of this public repository → Integration → Add. Install the pinned v0.3.1 test version. Restart HA when ready.
3. Settings → Devices & services → Add integration → Curtain 4 Local (2025 backport).
4. Confirm the already-calibrated master and, for a pair, the independent secondary advertisement and read-only encrypted chain response. The existing official app pairing and calibration must remain unchanged.
5. The encrypted device key may be supplied manually. An optional one-time account key lookup through SwitchBot's HTTPS account API requires a SwitchBot account with a password (no OAuth implementation in this backport). Password/token not stored; the device key is stored in the HA config entry. Never share credentials, keys, or backups. The account flow has not been tested against live hardware.
6. Verify existing HA entities still update. During a supervised hardware test, start with a small movement and stop. Validate both roles, group movement, speed modes, actual position, app-driven changes, re-start and rollback. Use the official app to stop if any action is not confirmed or only one unintended motor moves. Do not run example automations until the test succeeds. No automatic movement on startup/discovery.

## Rollback
Remove only Curtain 4 Local config entries. Then remove this custom repository/integration from HACS and restart HA. Restore the earlier backup if necessary. Leave the built-in SwitchBot integration unchanged. Never unpair, re-calibrate, reset, change encryption keys, configure group links or update device firmware as part of this test.

## Limitations
Physical paired/individual motor control, speed modes, current firmware, active proxy routing, real account login, and live HA coexistence remain unverified. If model identity, chain layout, key or secondary advertisement cannot be confirmed, fail closed. No unrelated discovery, network scans or device configuration writes. The custom component does not support direct HACS ZIP upload; the repository must be public as required by HACS.

## Test evidence and attribution
34 mocked/unit tests passed on HA 2025.12.2 / Python 3.13.5; native HA service registration and four example script schemas accepted. No physical motors were tested. KifKick/ha-switchbot-ble MIT code from commit 246ea17e26f5d7ef6cc7c7109eb89e4a71fec1f2, vendored connection.py, crypto.py and errors.py only; raw-frame logging removed and hex key validation tightened. Protocol notes:
- https://github.com/KifKick/ha-switchbot-ble/blob/246ea17e26f5d7ef6cc7c7109eb89e4a71fec1f2/docs/curtain-track-4.md
- https://github.com/KifKick/ha-switchbot-ble/blob/246ea17e26f5d7ef6cc7c7109eb89e4a71fec1f2/docs/curtain-3.md
- https://github.com/sblibs/pySwitchbot/pull/632

Not affiliated with SwitchBot, HACS or Home Assistant. See LICENSE and the separate vendored license.

### v0.3.1 diagnostic build
Enrollment reports the failing GATT, encrypted-session, encrypted-status or pair-chain stage without logging secrets, device keys or raw frames. Motion commands and fail-closed pairing checks are unchanged.

### 0.3.2 (experimental)
Refines the two-motor chain parser: documented master role and partner slot; does not assume the first slot echoes the master, and recognizes a consistent reversed-address echo. Requires the exact calibrated secondary advertisement and two matching read-only chain responses. Secondary advertisements with chain length 1 can be accepted only when independently associated by this chain; every movement still rechecks the exact stored partner. Structural diagnostics disclose no raw frames or addresses. Hardware validation remains pending.
