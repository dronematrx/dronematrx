---
title: Introduction
---

This handbook is for the people who plan and fly missions. It needs no programming knowledge. The pictures come from the real application with demonstration data; the numbers in the pictures match the numbers in the text.

## What Drone MatrX does

You mark an area on a map and choose how many drones to use. Drone MatrX splits the area into flight lanes, gives each drone its share and checks the plan against no-fly zones and battery levels. You can fly the plan in a simulator first. After a flight you can play it back and download a report.

## Sign in

![Sign-in page](/img/handbook/01-login.png)

1. Enter your e-mail address. An administrator creates your account or sends you an invitation.
2. Enter your password.
3. Press **Sign In**. The fleet page opens.

Sign out with **Log out** at the top right, especially on a shared computer.

## The fleet page

![Fleet page](/img/handbook/02-fleet-overview.png)

1. Opens the menu.
2. Search, your name and role, **Log out**, notifications (the bell) and the clock.

**Fleet wall** shows the radio link of every drone that is sending data. The table below it lists all drones with status, battery, flight mode and the time of the last message. Select a drone to see its sensors and maintenance history.

| Status | Meaning |
|---|---|
| Online | Connected and ready |
| Active | Connected and in use |
| Warning | Connected, but something needs attention |
| Offline | No contact |

:::note
**Degrade Wi-Fi**, **Degrade LTE** and **Restore** are practice buttons for demonstration drones. They let you see how a weak connection looks.
:::

## The menu

![Menu](/img/handbook/03-navigation.png)

| Menu item | Use it to |
|---|---|
| Auto Mission | plan and launch a mission from one page |
| Mission Control | watch and command drones that are flying |
| Drone Setup | connect and calibrate a real drone |
| Mission | list, plan and simulate missions |
| Flight Plan | see drones, zones and planned routes on a large map |
| Analyse | see statistics on missions, flight hours and detections |
| Fleet | see all drones |
| Reports | replay flights and make reports |
| Settings | manage zones, users and other settings |

You see only the items your role allows.

## Roles

| Role | Can do |
|---|---|
| Observer | See fleet, missions and statistics |
| Analyst | The same, and make and download reports |
| Operator | The same, and plan, simulate and fly missions, and manage drones and zones |
| Administrator | Everything, including users, API keys and the audit log |

If a button is missing, your role probably does not include it. Ask an administrator.

## Words used in this handbook

| Word | Meaning |
|---|---|
| AOI | Area of interest: the area the mission covers |
| NFZ | No-fly zone |
| Geofence | A boundary on the map that drones must stay inside or outside of |
| RTL, RTH | Return to launch, return to home: the drone flies back to where it started |
| Hold | The drone stays where it is, in the air |
| CBBA | The method that divides the work between the drones. "CBBA converged" means the division is complete |
| SITL | Software-in-the-loop: a simulated drone running real autopilot software |
| Arm | Release a mission or a drone for flight |

Next: [Mission planning](./mission-planning.md).
