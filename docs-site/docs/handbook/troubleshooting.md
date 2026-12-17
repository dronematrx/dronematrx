---
title: Troubleshooting
---

## In the air

Safety comes first. With a real drone, the safety pilot takes over with the transmitter; look for the cause after landing.

| What you see | What to do |
|---|---|
| The connection state is not **LIVE LINK** | The positions are old. Reload the page. If it stays so, check your network and *Settings → System Health* |
| A drone is **STALE** or **OFFLINE** | The server gets no data from it. A real drone follows its own safety settings, usually return to home. Keep it in sight |
| A command is *rejected* | Read the reason next to it. The drone may already be landing or may not know this command |
| A command is *timed out* | The drone did not confirm it. Look at the map: did it obey? If not, send **RTL** |
| *Pilot / autopilot has control* | The safety pilot has taken over. Release only after talking to the pilot |

## While planning

| What you see | What to do |
|---|---|
| **NFZ Conflict · Launch Blocked** | Move the area away from the zone |
| **CBBA Failed to Converge** | Press **Run CBBA** again. If it fails again, make the area smaller or use fewer drones |
| **Arm** is grey | Press **Validate** and solve everything marked *error* |
| *Carries none of the required sensors* | Choose another drone, or remove a sensor the job does not need |
| *battery_below_…* | Charge the drone, or lower the limit in step 5 if that is safe |
| The map is grey | The map pictures need internet. Places you viewed before are still available |

## In the simulator

| What you see | What to do |
|---|---|
| *Simulator capacity: offline* | The simulation host is not running. Ask your administrator |
| A red cross in the preflight checklist | Read the text beside it. Most often the plan is older than the last change: generate it again |
| Terrain cannot be loaded | Choose *Flat* under *Terrain* |
| *FPS guardrail* | The computer is too slow for this speed. The speed was lowered automatically; use fewer drones |
| **Pause** is refused | This simulator cannot pause. Let the mission finish, or press **Stop** |

## Replay and reports

| What you see | What to do |
|---|---|
| *Nothing to replay yet* | The mission has no recorded data because it never flew |
| *No recorded video* | No camera was connected during the flight |
| A report says *failed* | Press **Generate report** again. If it fails again, check *System Health → Object storage* |
| A download link no longer works | It is older than 7 days. Download the file again from the **Report** tab |

## Signing in

| What you see | What to do |
|---|---|
| Wrong e-mail or password | Check capital letters. An administrator can create a new invitation |
| You are signed out | The session ended. Sign in again; saved missions are not lost |
| A menu item is missing | Your role does not include it. See [Roles](./introduction.md#roles) |

## Ask for help

Write down the time, the name of the mission, the drone, and the exact message, and send a picture of the screen. Never send passwords or API keys.
