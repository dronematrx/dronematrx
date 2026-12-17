---
title: Live flight operations
---

Open **Mission Control** in the menu. It shows everything that is flying now.

![Mission Control](/img/handbook/22-mission-control.png)

1. Counts for the whole fleet. **Stale/offline** drones have not reported recently.
2. The list of drones. Click one to select it.
3. The map with drones, zones and warnings. **Layers** chooses what is shown.
4. Commands for all drones at once.
5. The state of the live connection. If it is not **LIVE LINK**, the positions you see are old.
6. Video and detections.

| Label | Meaning |
|---|---|
| Kinematic demo | a demonstration drone |
| SITL | a simulated drone with an autopilot |
| Hardware | a real drone |
| No source | nothing to command here. Drones of a running simulation also show this: control them on the [simulation page](./simulation.md#during-the-flight) |

## Command one drone

![Commands for one drone](/img/handbook/23-drone-commands.png)

1. The selected drone: mode, height, battery and position.
2. The commands it can take now. Grey buttons are not possible at the moment.
3. What happened to your last commands.

| Button | The drone |
|---|---|
| Hold | stops and waits in the air |
| RTL | flies back to its starting point and lands |
| Resume | continues after a hold |
| Land | lands where it is now |
| Go to | flies to a point you click on the map |

A command is finished only when its state is **confirmed**. Then the drone's own data shows that it obeyed. If it says *rejected*, *failed* or *timed out*, read the reason next to it and try again or choose another command.

## Command all drones

![Command for all drones](/img/handbook/24-fleet-command.png)

1. The drones that will get the command.
2. The drones that will not, and why.

Scroll down to the buttons:

![Confirm or cancel](/img/handbook/24b-fleet-command-confirm.png)

1. **Cancel** changes nothing.
2. This button sends the command and then shows the result for each drone.

Use **RTL ALL** when all drones should come home. **LAND ALL** makes every drone land where it is, also above people, water or trees. Use it only if staying in the air is more dangerous.

## Warnings

Warnings appear on the map, as small messages, and in the list behind the bell.

| Warning | What happens | What you do |
|---|---|---|
| Geofence breach | After 5 seconds (adjustable) a simulated drone is ordered to return. A real drone is only reported | Send **RTL**; with a real drone, the safety pilot acts |
| Battery low | Depends on the [recovery settings](./settings.md#safe-landing-and-recovery) | Check that the drone returns |
| Link lost | The autopilot in the drone follows its own safety settings | Watch the sky; have the safety pilot ready |
| Automatic command refused | The system could not help this drone | Act yourself now |

## Detections

![Detections](/img/handbook/25-detections.png)

1. Objects that the cameras recognised, such as people or vehicles. In this picture the list is empty, because the demonstration drones have no camera.

Look at each one and press **Accept** or **Reject**. The percentage says how sure the program is, not how often it is right. Never rely on an unreviewed detection.

## Real aircraft {#real-aircraft}

:::danger Before every real flight
A trained safety pilot holds the radio transmitter and can take over at any moment. Follow the law and the rules of your organization. Drone MatrX does not replace either.
:::

1. Set the drone up once under **Drone Setup**. Twelve steps lead you through identity, radio, calibration, safety settings and a motor test **without propellers**.
2. Fly the plan in the simulator first.
3. Open **Auto Mission**, choose **Real drones**, and plan. By default real drones fly no higher than 30 m.
4. Confirm the five safety points: safety pilot ready, area clear, observer present, flight permitted, weather suitable. The permission is recorded with your name and ends by itself after at most 30 minutes.
5. Press **Launch**. The drones start one after another, every 10 seconds.

The pilot can take control with the transmitter at any time. Drone MatrX then refuses its own commands for that drone until you release it and give a reason.

There are no pictures of this part: they need a real drone, and this handbook shows only pictures of the running application.

Next: [Mission replay](./replay.md).
