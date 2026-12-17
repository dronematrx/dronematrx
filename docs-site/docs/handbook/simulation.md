---
title: Simulation
---

A simulation flies your mission with simulated drones that run real autopilot software (PX4), over the real terrain of the place. Nothing can be damaged, so use it to practise and to try a plan before a real flight.

## Set up

In **Mission**, type a name and press **New Simulation**. Work from top to bottom; a green tick marks a finished section.

![Simulation setup](/img/handbook/18-simulation-setup.png)

1. Choose the task.
2. Draw the area: **Rectangle** and two corners on the map, then **Save AOI**. A square of 200 m is a good first area.
3. Choose the number of drones.
4. **Place drones** puts them in a corner of the area.

Then:

- **Flight parameters**: keep the suggested values, or change height, speed and overlap. Press **Generate mission plan**.
- **Simulation world**: press **Generate Gazebo world**. If the terrain data cannot be downloaded, choose **Flat** under *Terrain*.

## Check and start

![Ready to start](/img/handbook/19-simulation-ready.png)

1. Press **Run preflight checklist**. Every line must have a green tick. A red cross comes with a reason.
2. Press **Start simulation**. Starting takes about a minute; the state changes to **RUNNING** when the drones fly.

## During the flight

![Simulation running](/img/handbook/20-simulation-running.png)

1. Progress: time, finished lanes (tasks) and covered area.
2. **Pause** stops the simulation; **Resume** continues it.
3. Speed: up to 10 times faster than real time, if the computer can keep up.
4. **Stop** ends the simulation normally. **Abort** ends the mission for good.
5. Every drone with state, mode, battery and height.

On the map, dashed lines are planned routes and solid lines are what was flown.

![Event list](/img/handbook/21-simulation-events.png)

1. Everything that happened, newest first.

### Practise emergencies

Under **Failure injection** you can stop a drone, disturb its GPS, cut its radio link, drain its battery or add wind. Watch how the remaining drones take over the open lanes.

## The result

![Simulation report](/img/handbook/26-simulation-report.png)

1. Whether the simulation completed.
2. Finished tasks.
3. Covered area.

You can [replay](./replay.md) the flight and [make a report](./reports.md) as for a real one.

Next: [Live flight operations](./live-operations.md).
