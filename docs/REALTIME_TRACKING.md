# Real-time truck tracking

Positions are **simulated at city level by default**. To show real trucks, have a tracker or driver app post pings.

## Send a GPS ping
```
POST /api/v1/trucks/{truckId}/location
X-Device-Key: <TRACKER_API_KEY>        (only needed if TRACKER_API_KEY is set)
{ "lat": 11.3410, "lng": 77.7172, "speedKmh": 48 }
```
The backend updates the position, names the nearest city, and recalculates the ETA to the destination.
Ping every 10-30 seconds; pings are not written to the event log, only mirrored to the stream (Condense when configured).

## Update what the truck is doing
```
POST /api/v1/trucks/{truckId}/status
{ "status": "Returning", "loadedWeightKg": 0, "loadedVolumeM3": 0, "destination": "Coimbatore" }
```
Statuses: `Available`, `Loading`, `In Transit`, `Unloading`, `Returning`. A truck set to `Available` must have no open
bookings (release it from the admin console first).

## What the map shows
`GET /api/v1/fleet/live` returns every truck with:

| Field | Meaning |
|---|---|
| `movementState` | Moving with shipment / Moving empty / Returning with shipment / Returning empty (empty run) / Parked - free / Loading / Unloading |
| `spaceLeftKg`, `spaceLeftM3`, `spaceLeftPct` | Room still free on the current leg |
| `canTakeMoreLoad`, `opportunity` | Whether another load can be added, and a plain-language hint |
| `emptyRun` | Moving with nothing on board |

Poll it every 5-10 seconds (or on a map refresh). Filters: `?phase=returning`, `?has_space=true`, `?empty_run=true`.

## Security
Set `TRACKER_API_KEY` in `.env` and give the same value to your devices; requests without a matching `X-Device-Key`
get HTTP 401. Without it the endpoints are open, which is fine for a local demo only.

## Honest limits
Distances and ETAs are straight-line estimates times a route multiplier, not road routing. Positions are only as real
as the pings you send.
