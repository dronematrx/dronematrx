## Conventions

**Authentication.** Every request needs one of these headers. See [Getting started](../getting-started.md#4-create-an-api-key) for how to create a key.

| Header | For |
|---|---|
| `X-API-Key: dmx_…` (or `Authorization: Bearer dmx_…`) | applications |
| `Authorization: Bearer <access token>` | a signed-in user (`POST /auth/login`) |

A credential sees only its own organization. Resources of others answer `404`, as if they did not exist.

**Responses.** One resource, a list, and an error always look like this:

```json
{"data": {"id": "…"}}
{"data": [{"id": "…"}], "pagination": {"page": 1, "page_size": 25, "total": 60, "total_pages": 3}}
{"error": {"code": "MISSION_NOT_FOUND", "message": "Mission not found", "details": null, "request_id": "…"}}
```

Use `code` in programs and `message` for people. Quote `request_id` (also in the `X-Request-ID` header) when you report a problem. For `VALIDATION_ERROR`, `details` is a list of `{"field", "message"}`.

**Pagination.** `page` starts at 1, `page_size` is at most 100. **Sorting:** `sort=-created_at,name`, where `-` means descending. **Filters** that accept several values are repeated: `status=active&status=completed`.

**Times** are UTC in ISO 8601 (`2026-12-17T10:15:00Z`). **Positions** are WGS 84. **Altitudes** are metres above the take-off point, speeds are m/s, battery levels are percent.

**Unknown fields** in a request body are refused, so that a typing mistake does not go unnoticed.

**Limits.** Defaults, per minute: 120 requests per credential (a key can have its own limit), 600 per organization, and 20 sensitive operations per credential. `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (seconds) are in every answer to an authenticated request. A `429` has `Retry-After`.

**Roles of a key.** OBSERVER reads. ANALYST also generates and downloads reports. OPERATOR also creates and controls missions. A key is never ADMIN, and never has more rights than the person who created it has today.

:::warning Real aircraft
The API never commands real aircraft. Starting, pausing or cancelling a mission that uses one is refused with `HUMAN_APPROVAL_REQUIRED`: a person does that in Mission Control, after giving the flight permission there.
:::

