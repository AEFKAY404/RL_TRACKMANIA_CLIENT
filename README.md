# Trackmania vision RL Windows bridge

Windows-side foundation for a vision-first Trackmania 2020 reinforcement-learning
system. This project captures the Trackmania window, resizes it to a compact
image, sends it to a Mac policy server, receives three control values, and can
apply them through a virtual Xbox 360 controller.

It does not implement reinforcement learning, a neural network, rewards, OCR,
process-memory access, or online-competition automation. The old telemetry and
Openplanet experiments remain in the repository for history but are not imported
or used by the vision client.

## Requirements

Current DXcam 0.3 wheels require 64-bit CPython 3.10-3.14. This PC has Python
3.14 available through the `py` launcher, while the bare `python` command still
resolves to incompatible Python 3.9.7. Create a 3.14 environment explicitly:

```powershell
cd C:\Users\akash\Desktop\trackmania_win\trackmania-rl-windows
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Dependencies:

- `numpy`: contiguous uint8 frame arrays.
- `opencv-python`: resize, BGR/gray/RGB conversion, preview, and optional JPEG.
- `windows-capture`: persistent Windows.Graphics.Capture session for one HWND.
- `dxcam[cv2]`: explicit, unsafe desktop-capture fallback for debugging only.
- `vgamepad`: Xbox 360 device API backed by ViGEmBus.

On Windows, installing `vgamepad` launches the ViGEmBus driver installer and
requires administrator approval. The upstream vgamepad project calls Windows
support stable, but ViGEmBus itself was retired and archived in November 2023.
Use only its final signed release and understand this maintenance limitation.
Verify the virtual controller with `Win+R`, `joy.cpl` before starting Trackmania.

## Capture design

The default `window` backend enumerates top-level windows, verifies the owning
executable is exactly `Trackmania.exe`, and creates one persistent
Windows.Graphics.Capture session bound to that HWND. It does not trust a window
title or recapture a desktop rectangle. The cursor and yellow capture border are
disabled. Client-area cropping is recalculated as the window moves or resizes,
and destruction/recreation of the game HWND causes the session to be rebuilt.

This is the production-safe capture path because desktop windows drawn over the
game are not part of the selected window's capture surface. Trackmania need not
have keyboard focus. A minimized game is rejected explicitly because Windows
does not provide reliable current frames for minimized windows.

DXcam remains available only through `--capture-backend dxcam`. It captures
desktop pixels and can therefore include PowerShell, browser, Explorer, or any
other overlapping window. There is deliberately no automatic fallback. Its
optional `--rect left,top,right,bottom` and `--output-idx` flags are debug aids.

Frames are captured as BGR NumPy arrays. Preprocessing resizes with OpenCV area
interpolation and returns contiguous uint8 data as either:

- Default grayscale: `(90, 160, 1)`, exactly 14,400 raw bytes.
- Optional RGB: `(90, 160, 3)`, exactly 43,200 raw bytes.

No float normalization or frame stacking occurs on Windows.

## Capture test

Open Trackmania in windowed or borderless-windowed mode, then run:

```powershell
python vision\vision_test.py --seconds 10 --hz 20
```

Optional preview or one sample image:

```powershell
python vision\vision_test.py --preview
python vision\vision_test.py --save-sample sample.png
python vision\vision_test.py --seconds 30 --hz 20 --preview --isolation-test
```

The test prints verified executable/PID/HWND/backend/client dimensions, sampling
rate, unique delivered-frame rate, and separate capture-retrieval and
preprocessing mean/median/interpolated-P95 timings. It does not save frames
unless `--save-sample` is supplied.

For the isolation test, first inspect focused Trackmania, then Alt+Tab and cover
it partially and fully with ordinary PowerShell, browser, and Explorer windows.
Those windows must never appear in the preview. Minimize Trackmania last; the
test must stop with a clear minimized-window error, never substitute desktop
pixels. Press Escape in the preview or Ctrl+C to stop. Re-run at 30 and 60 Hz:

```powershell
python vision\vision_test.py --seconds 10 --hz 30
python vision\vision_test.py --seconds 10 --hz 60
```

## Controller test

First open a safe local map and ensure no online competition is active:

```powershell
python control\control_test.py
```

The test warns and waits three seconds, then applies low-intensity throttle,
left/right steering, and brake steps. Every normal, error, and Ctrl+C exit resets
the controller to neutral. `VirtualGamepad.give_up()` taps Xbox B, the manually
verified Trackmania Give Up binding that resets the car and race timer.

## Integrated client

With a compatible Mac server listening on `192.168.1.12:6000`:

```powershell
python vision_client.py --host 192.168.1.12 --port 6000 --hz 20 --width 160 --height 90 --grayscale
```

Protocol v2 is the default RL mode. The original fixed-action server remains
available explicitly with `--protocol-version 1`; there is no auto-detection:

```powershell
python vision_client.py --protocol-version 1 --host 192.168.1.12 --port 6000
```

The integrated client uses a race-start state machine by default:

```text
INITIALIZING_GAMEPAD -> GAMEPAD_WARMUP -> ACTIVATING_GAME
                     -> WAITING_FOR_START_SCREEN -> PRESS_A
                     -> COUNTDOWN -> RACE_ACTIVE
```

It captures Trackmania, connects to the Mac, creates the virtual controller,
then sends repeated neutral updates during a default 2-second monotonic warm-up.
It taps Xbox A for 200 ms, releases it, keeps neutral for another 200 ms, and
then waits 2.72 seconds using a monotonic deadline. This includes roughly a
100 ms margin over the manually measured 2.62-second Trackmania countdown.
Creating the ViGEm device
proves only that the virtual device was created; it does not prove Trackmania
has selected it or that the A input changed game state.

Before A, the client activates the already verified Trackmania HWND and checks
that `GetForegroundWindow()` returns that exact handle. It first tries normal
`SetForegroundWindow`; a bounded thread-input attachment fallback is used only
when Windows foreground restrictions require it. The PID is rechecked before
activation. A destroyed HWND, changed owner, or five-second focus timeout aborts
episode startup while controls remain neutral. After focus succeeds, the client
waits 300 ms before A and intentionally leaves Trackmania in the foreground.

Focus verification has an API-free fast path when Trackmania is already the
foreground HWND. Otherwise it retries at bounded intervals, revalidates the
HWND/PID, tries ordinary activation, and uses thread-input attachment only when
needed. A final failure includes the target/foreground HWND and PID, foreground
process, minimized state, attempts, API outcomes, timeout, and last Win32 error.

No warm-up, confirmation-input, transition, or countdown frame is sent to the
Mac. At `RACE_ACTIVE`, episode ID 0 and episode step 0 begin and the absolute
20 Hz schedule starts fresh. Only a complete observation/action interaction
increments the episode step, so `--iterations 300` means 300 active policy steps
after the countdown.

For a roughly 15-second fixed full-throttle run at 20 Hz (with the Mac fixed-
action server returning `0, 1, 0`):

```powershell
python vision_client.py --host 192.168.1.12 --port 6000 --hz 20 --iterations 300 --auto-start --gamepad-warmup-seconds 2.0 --focus-timeout-seconds 5.0 --focus-settle-ms 300 --confirm-hold-ms 300 --confirm-post-delay-ms 300
```

Use `--no-auto-start` for manual debugging; press Enter at GO when the controls
are unlocked. Automatic start currently uses a deterministic delay, not visual
timer detection, so unusual loading lag or changed countdown timing can offset
the first observation from the exact GO frame.

Safe transport-only benchmarking without creating or updating a controller:

```powershell
python vision_client.py --host 192.168.1.12 --port 6000 --iterations 1000 --no-control
```

RGB and JPEG are optional:

```powershell
python vision_client.py --rgb --encoding jpeg --jpeg-quality 80
```

RAW grayscale remains the default. The loop uses `perf_counter_ns()` and
absolute deadlines. Network/capture time consumes the current 50 ms budget;
there is no fixed sleep after each request. Missed schedule slots are counted
instead of causing accumulating drift.

PPO optimization pauses use two separate deadlines. If a response takes longer
than `--control-safety-timeout` (default 0.25 seconds), Windows neutralizes the
controller once but keeps the TCP stream and current episode/step alive. It
sends no additional observations while waiting. A matching ACTION can resume
the same step until `--training-pause-timeout` (default 30 seconds); only that
long deadline, peer closure, or a protocol error closes the stream. Statistics
report pause count, total/longest pause duration, and safety neutralizations.

```powershell
python vision_client.py --protocol-version 2 --host 192.168.1.12 --port 6000 --hz 20 --iterations 2048 --auto-start --control-safety-timeout 0.25 --training-pause-timeout 30
```

## Vision frame protocol (version 1)

TCP connection is persistent with `TCP_NODELAY`. Every message is a 34-byte
network-order header followed by exactly `payload_length` bytes:

| Offset | Type | Field |
|---:|---|---|
| 0 | `4s` | magic, ASCII `TMRL` |
| 4 | `uint8` | protocol version, `1` |
| 5 | `uint8` | encoding: `0` RAW, `1` JPEG |
| 6 | `uint16` | header size, `34` |
| 8 | `uint64` | frame ID |
| 16 | `uint64` | capture `perf_counter_ns` timestamp |
| 24 | `uint16` | width |
| 26 | `uint16` | height |
| 28 | `uint8` | channels, `1` or `3` |
| 29 | `uint8` | reserved, zero |
| 30 | `uint32` | payload length |

Struct format: `!4sBBHQQHHBBI`.

RAW bytes are tightly packed row-major uint8. A RAW payload must equal
`width * height * channels`. JPEG is a complete JPEG byte stream and retains the
declared decoded dimensions/channel intent. Receivers must use exact reads for
both header and payload and reject payloads over 16 MiB.

## RL bridge protocol (version 2)

All integers and floats use network byte order. TCP readers must use exact
reads. Windows-to-Mac messages are distinguished by four-byte magic values.

V2 observations use magic `TMRL` and a 42-byte
`!4sBBHQQIIHHBBI` header. It retains the v1 fields and inserts `episode_id`
and `episode_step` as uint32 fields after the capture timestamp. Width begins at
offset 32 and payload length at offset 38.

Mac-to-Windows commands start with an 8-byte `!4sBBH` header: magic `TMCM`,
version `2`, message type, and payload size.

- `ACTION` type `1`: 20-byte `!II3f` payload containing episode ID, episode
  step, steering, throttle, and brake; 28 bytes total. Windows rejects metadata
  that does not match the observation being answered.
- `RESET_EPISODE` type `2`: no payload; 8 bytes total.

Windows-to-Mac status is a fixed 16-byte `!4sBBHII` message: magic `TMST`,
version `2`, status type, size `16`, episode ID, and episode step.

- `RESET_ACCEPTED` type `1`: controls are already neutral and observations have
  stopped; its episode ID identifies the pending episode.
- `RACE_READY` type `2`: the timer-based countdown gate has completed. Mac then
  waits for the matching episode step 0 observation before replying.

```text
observation E7/Sn -> RESET_EPISODE
controller neutral -> RESET_ACCEPTED E8/S0
(no observations during focus/restart/countdown)
RACE_READY E8/S0 -> observation E8/S0 -> ACTION E8/S0
```

The fast-race reset input is Xbox B (`XUSB_GAMEPAD_B`) through
`VirtualGamepad.give_up()`. Manual Trackmania testing verified that B invokes
Give Up, returns the car to the start, and resets the race timer. Initial map
start remains a separate Xbox A action; A is not pressed after a B reset.

```text
RACE_ACTIVE -> RESET_REQUESTED -> NEUTRALIZING -> ACTIVATING_GAME
            -> RESTARTING_RACE -> COUNTDOWN -> RACE_ACTIVE
```

The successful return to `RACE_ACTIVE` increments `episode_id` exactly once,
sets `episode_step` to zero, records a new monotonic episode start timestamp,
and only then enables observations and actions again.

### Manual reset integration test

On the Mac, run the standard-library protocol-v2 fixed-action/reset server:

```bash
python3 rl_bridge_test.py --bind 0.0.0.0 --port 6000 --reset-count 2 --steps-before-reset 100 --steps-after-reset 100 --throttle 1
```

Then on Windows, with a safe local map open:

```powershell
python vision_client.py --protocol-version 2 --host 192.168.1.12 --port 6000 --hz 20 --iterations 300 --auto-start --give-up-hold-ms 200 --give-up-post-delay-ms 200
```

Visually verify Xbox B/Give Up resets each run, no driving occurs during either
reset/countdown, and driving resumes only after each `RACE_READY`. The test
server checks episode 0 -> 1 -> 2 and requires every episode to start at step
zero.

## Legacy action protocol (version 1)

The server sends exactly 12 bytes after every frame: `!3f` in this order:

1. steering, expected `-1.0 .. 1.0`
2. throttle, expected `0.0 .. 1.0`
3. brake, expected `0.0 .. 1.0`

The client rejects NaN/infinity and clamps finite out-of-range values before
application. Steering maps to left-stick X, throttle to right trigger, and brake
to left trigger.

## Trackmania UI supervisor (protocol v3, validation required)

`GameSupervisor` is an opt-in environment-control gate between the existing
HWND-only Windows.Graphics.Capture source and the observation encoder. It uses
the existing `RaceStartStateMachine` for controller warm-up, focus, A/B input,
countdown, and episode activation rather than creating a competing episode
lifecycle. Its visual results are `PRESS_A_TO_START`, `POST_RUN_MENU`,
`RACE_FINISHED`, and `NO_KNOWN_INTERRUPTION`. Normal racing is intentionally not template-matched.
`RACE_ACTIVE`, `COUNTDOWN`, and `RECOVERING` are internal states only.

Reference images are machine-local and not committed. Capture them from the real
game at the exact display/UI settings used for training. With the target screen
visible, either drag an interactive ROI:

```powershell
python ui_detection\capture_template.py --name press_a_to_start
python ui_detection\capture_template.py --name post_run_restart_menu
python ui_detection\capture_template.py --name race_finished
```

or provide a measured pixel ROI as `x,y,width,height`:

```powershell
python ui_detection\capture_template.py --name press_a_to_start --roi 640,760,640,180 --threshold 0.92
```

The ROI numbers above are syntax examples only, not Trackmania reference
coordinates. Production requires the three real interruption references
above. The
tool saves the actual cropped PNG under
`ui_detection\templates\` and writes its normalized ROI and threshold to
`ui_detection\templates.json`. Templates and local configuration are ignored by
Git. Matching converts the captured ROI to grayscale and uses OpenCV
`TM_CCOEFF_NORMED`; each template has its own configured threshold and matching
never scans unrelated screen areas. Legacy `countdown` and `race_active`
entries are ignored before image loading, so missing old images cannot fail
startup and dynamic race pixels never participate in supervision.

Inspect scores and rectangles without connecting to PPO:

```powershell
python ui_detection\debug_detector.py --config ui_detection\templates.json
```

The overlay shows detected state, best score, effective threshold, and matched
ROI. To add `race_finished`, leave the real time-ended/session-finished panel on
screen, run its capture command above, and select a small distinctive stable ROI
rather than the whole screen. Validate all scores with the debug command.
Recapture references whenever resolution, aspect ratio, language, or UI scale
changes. No race-finished image is fabricated or included by the code.

The standalone Restart-selection diagnostic remains available, but it is never
called by `GameSupervisor`. If desired, test one candidate manually with:

```powershell
python ui_detection\menu_navigation_test.py --action a --hold-ms 200
python ui_detection\menu_navigation_test.py --action b --hold-ms 200
```

Each diagnostic focuses the verified HWND, waits three seconds, sends/releases
exactly one candidate button, and neutralizes in `finally`. Production UI
interruptions never press A, B, keyboard keys, or menu-navigation controls.

Once both templates and the Mac v3 implementation are ready, the Windows
command is:

```powershell
python vision_client.py --protocol-version 3 --ui-supervision --ui-template-config ui_detection\templates.json --ui-clear-stability-seconds 0.5 --ui-manual-recovery-timeout 300 --host 192.168.1.12 --port 6000 --hz 20 --iterations 300 --auto-start
```

A known interruption is classified before preprocessing/transmission,
immediately neutralizes controls, ends the current episode, and emits one
`ENV_PAUSED`. Windows remains connected and captures locally for detection, but
sends no observations and applies no policy actions while the user clears the
screen manually. Neither interruption may match continuously for
`--ui-clear-stability-seconds` (default 0.5 seconds); any reappearance resets
that timer. Windows then emits `ENV_RECOVERING` for the replacement episode,
runs the neutral monotonic `--countdown-seconds` timer (default 2.72 seconds),
and emits `RACE_READY` at step 0. It does not require a normal-race visual match.
The manual wait fails closed after `--ui-manual-recovery-timeout` (default 300
seconds). This is independent of the Mac trainer-pause timeout.

Initial automatic Xbox A startup and ordinary Mac-requested Xbox B/Give-Up
resets remain unchanged; only unexpected supervisor interruptions are manual.
Each interruption template is tested against its own threshold. If none passes,
the result is `NO_KNOWN_INTERRUPTION` and RL continues normally.

Shutdown statistics report total UI interruptions plus separate counts for
`PRESS_A_TO_START`, `POST_RUN_MENU`, and `RACE_FINISHED`.

### Protocol v3 authoritative Mac handoff

V3 preserves every v2 struct and size. Only the version byte changes from `2`
to `3`, and two status types are added. There is no negotiation or automatic
version detection; both peers must be launched with the same version.

- Observation: magic `TMRL`, 42-byte `!4sBBHQQIIHHBBI` header, version `3`,
  followed by the declared image payload. Field meanings and offsets equal v2.
- Mac command header: magic `TMCM`, 8-byte `!4sBBH`, version `3`.
- `ACTION` type `1`: 20-byte `!II3f` payload; 28 bytes total.
- `RESET_EPISODE` type `2`: empty payload; 8 bytes total.
- Windows status: magic `TMST`, fixed 16-byte `!4sBBHII`, version `3`, status
  type, declared size `16`, episode ID, episode step.
- `RESET_ACCEPTED` type `1`: unchanged v2 semantics.
- `RACE_READY` type `2`: episode is active; the next observation is matching
  episode step 0.
- `ENV_PAUSED` type `3`: the active episode was truncated by Windows UI. Its
  episode ID/step identify the interrupted episode. Mac must stop awaiting an
  observation/action continuation for it.
- `ENV_RECOVERING` type `4`: Windows is alive, controls are neutral, no
  observations will arrive, and the episode ID is the pending replacement with
  step 0.

Expected interruption sequence:

```text
observation EN/Sn -> (later UI detected before next observation)
ENV_PAUSED EN/Sn
(human clears Trackmania UI; Windows sends no observations)
ENV_RECOVERING E(N+1)/S0
(internal neutral countdown; no observations)
RACE_READY E(N+1)/S0
observation E(N+1)/S0 -> ACTION E(N+1)/S0
```

Mac PPO optimization pauses remain the opposite-direction, existing mechanism:
Windows has already sent an observation and is waiting for its command. They do
not emit `ENV_PAUSED` or `ENV_RECOVERING` and retain the same episode/step.

## Safety and reconnect behavior

- Socket response timeout, malformed action, disconnect, capture loss, startup
  failure, Ctrl+C, and normal exit all neutralize steering and both triggers.
- A failed TCP stream is closed completely; the client reconnects after the
  configured delay instead of attempting to recover ambiguous framing.
- Missing/minimized Trackmania pauses sending and keeps controls neutral.
- The default capture backend never silently falls back to desktop capture.
- `--no-control` is available for protocol and performance testing.
- No control is sent until a complete, finite action packet has been received.

At shutdown the client reports frames sent, actions received, failures, capture
latency, network RTT, actual loop frequency, late starts, and dropped schedule
slots.

## Existing legacy files

`protocol.py` and `tm_client.py` preserve the original `!16f` benchmark. The
`telemetry/`, `telemetry_test.py`, and `openplanet/` paths are retained but are
not part of the vision architecture. Do not install or load the old Openplanet
plugin for this vision workflow.
