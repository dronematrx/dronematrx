---
title: Mission planning
---

You need the role Operator or Administrator. To practise without a drone, create a [simulation](./simulation.md) instead; the planning ideas are the same.

## Start a mission

Open **Mission** in the menu.

![Mission list](/img/handbook/04-missions.png)

1. Type a name that says where and why.
2. **Start Planning** opens the planning wizard.
3. **New Simulation** opens the simulation page instead.
4. All missions. Click one to see its summary, double-click to open it.

The wizard has six steps. **Next** saves the step. **Save & Exit** lets you finish later: the mission stays in the list.

## Step 1: Template

![Step 1](/img/handbook/05-wizard-template.png)

1. Choose the kind of work. The template fills in a suitable height, overlap and sensor. You can change them later.

| Template | Flies |
|---|---|
| Area survey | parallel lanes over the area, for photos |
| Search & rescue | small search cells, with a thermal camera |
| Infrastructure inspection | from one inspection point to the next |
| Mapping / photogrammetry | lanes in two directions, for maps and 3D models |
| Agriculture survey | crop rows at a fixed distance |
| Custom | your own waypoints in order |

## Step 2: Area

![Step 2](/img/handbook/06-wizard-area.png)

1. Press **Rectangle** and click two opposite corners on the map, or press **Polygon** and click every corner.
2. This line tells you what to do next and when the area is ready. Drag a corner to move it; **Clear** starts again.
3. Press **Next**.

Red hatched areas are no-fly zones. Keep your area away from them: the drones also need room to turn. You can also copy the area of an earlier mission.

## Step 3: Flight

![Step 3](/img/handbook/07-wizard-flight.png)

1. **Altitude** in metres, 10 to 120. AGL means above the ground; MSL means above sea level.
2. **Speed** in metres per second.

Higher flight means fewer lanes and less detail. More **side overlap** means more lanes and a longer flight. **RTH battery reserve** is the charge a drone must still have when it returns.

## Step 4: Sensors and drones

![Step 4](/img/handbook/08-wizard-drones.png)

1. Choose the sensors the job needs.

Below, tick the drones that may take part. A red line explains why a drone will not be used, for example *Carries none of the required sensors*.

## Step 5: Limits

![Step 5](/img/handbook/09-wizard-constraints.png)

1. **Min launch battery**: drones below this charge stay on the ground.
2. **Max tasks / drone**: the largest number of lanes for one drone.

**Link-loss policy** is what a drone does when it loses contact; *Return to home* is the usual choice. Tick the geofences that this mission must respect. No-fly zones are always respected.

## Step 6: Check the plan

![Step 6, plan ready](/img/handbook/10-wizard-review.png)

1. **CBBA Converged**: the work has been divided.
2. One card per drone: number of lanes, distance, time, and the battery at the start and at the end.
3. The result of the safety check. It must say **PASSED**.

The map shows the route of each drone in its own colour. **Coverage** should be close to 100 %. If you change something, press **Validate** again.

![Arm button](/img/handbook/10b-wizard-arm.png)

1. **Arm** releases the mission. The server repeats every safety check first. **Activate** then starts the mission record.

:::warning Real drones
Arming and activating a mission here does not make a real drone take off. Real drones are launched from **Auto Mission** or **Mission Control**, with a safety pilot present. See [Live flight operations](./live-operations.md#real-aircraft).
:::

### When the plan is blocked

![No-fly zone conflict](/img/handbook/11-no-fly-zone-conflict.png)

1. The area or a route touches a no-fly zone. The mission cannot be armed, and nobody can override this.

Go back to step 2, move the area, and continue to step 6 again. The list under **Validation** names every problem.

| Message | What to do |
|---|---|
| `NFZ_CONFLICT` | Move the area away from the zone |
| `DRONE_UNAVAILABLE` (warning) | That drone is left out. Charge it or choose another one |
| Tasks are unassigned | Add a drone, fly higher, make the area smaller, or accept it in step 5 |

## Auto Mission: the short way

**Auto Mission** in the menu asks only for the kind of mission, the area and the number of drones, in a simulation or with real drones. It chooses the drones and heights, creates a geofence 30 m around the area and checks the plan. You approve once to fly.

Next: [Simulation](./simulation.md).
