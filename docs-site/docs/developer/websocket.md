---
title: WebSocket
slug: /developer/websocket
---

`ws://<server>/api/v1/stream` (`wss://` behind TLS) sends telemetry and events the moment the platform has them. All messages are JSON text.

## Connect

Send the credential as a header, the same way as for REST:

```text
X-API-Key: dmx_…
```

A browser cannot set headers on a WebSocket. It sends the credential as its **first message**, within 5 seconds:

```json
{"action": "auth", "api_key": "dmx_…"}
```

`{"action": "auth", "token": "…"}` works with the access token of a signed-in user. A credential in the URL is ignored, because URLs end up in logs.

The server answers:

```json
{"seq": 1, "type": "welcome", "connection_id": "5f0c…", "fleet_id": "…", "role": "OBSERVER", "ping_interval_s": 20.0, "idle_timeout_s": 45.0, "sent_at": "2026-12-17T10:15:00.120000Z"}
```

## Subscribe

Nothing is sent until you subscribe.

```json
{"action": "subscribe", "id": "my-request", "channels": ["telemetry", "events"], "mission_id": "…"}
```

| Field | Meaning |
|---|---|
| `channels` | One or both of `telemetry` (role needs `fleet.view`) and `events` (`missions.view`). Every key role has both |
| `fleet_id`, `mission_id` or `drone_id` | Scope: at most one of them. Without any: the whole fleet. An organization has one fleet; its id is the organization id |
| `events` | Optional list of event names. Others are not sent |
| `id` | Optional. Any text or number; returned in the answer |

The answer is `{"type": "subscribed", "id": "my-request", "subscription_id": "…", …}`. Wait for it before you trigger something whose events you want to see.

`{"action": "unsubscribe", "subscription_id": "…"}` ends one subscription. A connection can have 50. A message that matches several of them is sent once, with all their ids in `subscriptions`.

A request that is refused does not close the connection:

```json
{"seq": 7, "type": "error", "id": "my-request", "code": "NOT_FOUND", "message": "Mission not found", "sent_at": "…"}
```

Codes: `INVALID_MESSAGE`, `UNKNOWN_ACTION`, `INVALID_CHANNELS`, `INVALID_EVENTS`, `INVALID_SCOPE`, `NOT_FOUND`, `FORBIDDEN`, `TOO_MANY_SUBSCRIPTIONS`, `TOO_LARGE`. Resources of other organizations answer `NOT_FOUND`.

## Telemetry messages

```json
{
  "seq": 42, "type": "telemetry", "subscriptions": ["9b1e…"], "emitted_at": "2026-12-17T10:15:01.204518Z",
  "fleet_id": "…", "mission_id": "…", "drone_id": "…",
  "data": {
    "latitude": 23.21561, "longitude": 72.63694, "altitude": 40.2, "ground_speed": 7.9, "heading": 182.0,
    "battery": 81.5, "flight_mode": "MISSION", "armed": true, "gps_status": "3D_FIX", "status": "active",
    "connection_status": "connected", "link_type": "wifi", "link_quality": 96.0, "timestamp": "2026-12-17T10:15:01.182000Z"
  }
}
```

| Field | Unit, meaning |
|---|---|
| `altitude` | m above the take-off point |
| `ground_speed` | m/s |
| `heading` | degrees, 0 is north |
| `battery`, `link_quality` | percent |
| `link_type` | `wifi`, `lte`, `lora`, or null when the source does not report it |
| `timestamp` | when the drone's position was measured |
| `emitted_at` | when the server handed the message to this stream |
| `mission_id` | the live mission of the drone, or null |

There is one message per drone and measurement. How many per second depends on the source: about 1 per second for the demo fleet. Attitude, vertical speed and satellite count are not part of the platform's telemetry and are therefore not sent.

## Event messages

```json
{
  "seq": 43, "type": "event", "subscriptions": ["9b1e…"], "emitted_at": "…", "fleet_id": "…",
  "event": "mission.started", "id": "0f2c…", "occurred_at": "2026-12-17T10:15:00.993000Z",
  "mission_id": "…", "drone_id": null, "severity": "info", "message": "North field: armed -> active", "source": null,
  "data": {"previous_status": "armed", "status": "active", "reason": "Started through the API"}
}
```

`severity` is `info`, `warning` or `critical`. An event is sent only after the change is stored, so a REST request made because of it sees the new state.

| Event | When | Main fields of `data` |
|---|---|---|
| `mission.created` | A mission was created | `name`, `mission_type`, `execution_mode`, `status` |
| `mission.status_changed` | It moved to planning, validating or armed | `previous_status`, `status`, `reason` |
| `mission.started` | It became active | the same |
| `mission.paused` | Paused: the simulation stopped, or the drones were told to hold | `kind`, and `simulation_id` in a simulation |
| `mission.resumed` | Continued after a pause | the same |
| `mission.completed` | It finished | `previous_status`, `status`, `reason` |
| `mission.cancelled` | A person or an API key aborted it | the same |
| `mission.failed` | The platform aborted it, for example because every drone was lost | the same |
| `drone.connected` | Telemetry of a drone came back | |
| `drone.disconnected` | No telemetry for more than 5 seconds | `stale_after_s` |
| `drone.alert` | Any other safety or operational alert | `kind`, position if known |
| `battery.warning` | The low-battery threshold was reached | `kind`, position if known |
| `geofence.violation` | A drone left its allowed area or entered a forbidden one | `geofence_id`, `latitude`, `longitude`, `altitude`, `response_status` |
| `geofence.response` | What the platform did about it | the same |
| `geofence.cleared` | The drone is back in the allowed area | the same |
| `detection.created` | A perception model reported an object | `detection_id`, `label`, `confidence`, `latitude`, `longitude`, `test_fixture` |

New event names and new fields can be added within version 1. Ignore what you do not know.

## Stay connected

**Heartbeat.** The server sends `{"type": "ping"}` every 20 seconds. Answer `{"action": "pong"}`. A connection that sends nothing for 45 seconds is closed. `{"action": "ping"}` works in the other direction and returns `pong`.

**Order.** `seq` counts the messages of a connection, starting at 1. Within a connection nothing is reordered.

**Slow clients.** Up to 1000 messages wait for a client. Then the oldest *telemetry* is dropped, never an event. If only events are waiting, the connection is closed with 4413.

**Reconnect** after any close except 4401, with growing pauses. Then subscribe again, and fetch what you missed with [`GET /missions/{id}/events?after=…`](./api/missions.md#missionEvents). Those events have the same `id`, so duplicates are easy to skip. `drone.connected`, `drone.disconnected` and collision-avoidance alerts are not stored and exist only on the stream.

| Close code | Meaning |
|---|---|
| 4401 | Not authenticated, or the credential was revoked or has expired. Do not retry with the same one |
| 4408 | Nothing received for 45 seconds |
| 4413 | The client is too slow |
| 4429 | Too many connections (10 per credential, 100 per organization), refused credentials, or more than 120 messages sent in a minute |
| 1011 | Sending failed |
| 1001 | The server is shutting down |

## Latency

The goal is less than 100 ms from the event in the backend to the client. Measured on one computer, with the server and all clients in one Linux container and real telemetry of 6 demo drones for 60 seconds:

| | 20 clients | 80 clients |
|---|---|---|
| Telemetry, `emitted_at` to client: median / 99 % / maximum | 3.1 / 6.7 / 10.5 ms | 8.8 / 17.3 / 31.3 ms |
| Events, `emitted_at` to client: median / 99 % / maximum | 4.7 / 10.4 / 11.4 ms | 10.4 / 25.4 / 28.5 ms |
| From the drone's `timestamp` to client, including the platform's message bus: median / 99 % / maximum | 23.8 / 44.1 / 60.9 ms | 48.5 / 93.8 / 130.6 ms |

A network adds its own delay. Measure yours with `python backend/scripts/bench_stream.py --url http://localhost:8000`.

## Examples

```python file=examples/stream.py
```

In a browser:

```js file=examples/stream-browser.js
```
