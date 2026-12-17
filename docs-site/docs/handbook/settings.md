---
title: Settings and permissions
---

Open **Settings** in the menu.

![Settings](/img/handbook/13-settings-organization.png)

1. The sections. You see those your role allows.

The section **Organization** holds name, contact, logo, time zone and default values. Only administrators can change it.

## Geofences and no-fly zones

![Geofences](/img/handbook/12-geofences.png)

1. Give the zone a name that others understand.
2. Choose the type.
3. Press **Polygon** (or **Rectangle**) and click the corners on the map.
4. Press **Save Zone**.
5. All zones, with their maximum height. The pencil changes a zone, the bin deletes it.

| Type | Meaning |
|---|---|
| Inclusion | Drones must stay inside. With several, inside at least one |
| Exclusion | Drones must stay outside |
| No-fly zone (NFZ) | Drones must stay outside, always. A mission that touches one cannot be armed |

:::warning
Drone MatrX knows only the zones that somebody entered here. It does not download official airspace data. Check the official map of your country before you fly.
:::

As soon as one inclusion zone exists, drones outside every inclusion zone cause a warning. Draw one that covers your whole working area. You can also load zones from a GeoJSON or KML file.

## Safe landing and recovery

![Recovery settings](/img/handbook/17-settings-recovery.png)

1. What to do after leaving a geofence, after a lost link and when the battery is low.

Add **landing sites** that are flat, free and reachable. A drone with a low battery flies to the nearest one it can reach; without one, it returns to its start. For real drones the system only warns you, unless your administrator switched on automatic return.

## Users and roles

Administrators only.

![Users](/img/handbook/14-settings-users.png)

1. **Invite** creates a link with which a person chooses their own password.
2. **Create with password** creates the account at once.
3. All users. Change a role in the list. **Deactivate** blocks a person who leaves; use it instead of **Delete** if you want to keep the account's history.

Give each person the lowest role that is enough. Do not share accounts: the audit log records who did what.

## API keys

Administrators only. A key lets another program use Drone MatrX, for example a display in the control room.

![API keys](/img/handbook/15-settings-api-keys.png)

1. **New key** opens the form.
2. Choose the role. *Observer* is enough for a program that only reads.
3. **Create key** shows the key once. Copy it to the program right away.
4. All keys. **Rotate** replaces a key; **Revoke** stops it at once.

Treat a key like a password. Revoke it if somebody who should not have it has seen it. Programs cannot command real drones with a key.

## System health

![System health](/img/handbook/16-settings-health.png)

Operators and administrators can check here whether every part of the system works. Look here first when something does not respond. *Not used* is not a fault.

## Audit log

Administrators see who changed what and when. The log cannot be changed or deleted.

Next: [Troubleshooting](./troubleshooting.md).
