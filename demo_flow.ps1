# LoadLoop - Steps 4 to 7 automatically (finds real IDs for you)
# Run from the backend folder while the backend is running:
#   powershell -ExecutionPolicy Bypass -File .\demo_flow.ps1

$api = "http://localhost:8000/api/v1"

function Line($t) { Write-Host ""; Write-Host "==== $t ====" -ForegroundColor Cyan }

function Call($method, $path, $body = $null) {
    $p = @{ Method = $method; Uri = "$api$path"; ContentType = "application/json" }
    if ($null -ne $body) { $p.Body = ($body | ConvertTo-Json -Depth 10 -Compress) }
    try {
        $r = Invoke-RestMethod @p
        return @{ ok = $true; code = 200; data = $r }
    } catch {
        $code = 0
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        $msg = $_.ErrorDetails.Message
        if (-not $msg) { $msg = $_.Exception.Message }
        return @{ ok = $false; code = $code; data = $msg }
    }
}

# ---------- health check ----------
$h = Call GET "/health"
if (-not $h.ok) { Write-Host "Backend is not reachable at $api. Start it first (uvicorn app.main:app --reload --port 8000)." -ForegroundColor Red; exit 1 }
Write-Host ("Backend OK. Trucks: {0}  Shipments: {1}  Groups: {2}" -f $h.data.data.trucks, $h.data.data.shipments, $h.data.data.groups)

# ---------- STEP 4a/4b: find a Recommended group that has a truck match ----------
Line "STEP 4a/4b - find a group and its best truck"
$groups = (Call GET "/consolidation/groups").data
$recommended = @($groups | Where-Object { $_.status -eq "Recommended" })
Write-Host "Recommended groups: $($recommended.Count)"
$groupId = $null; $truckId = $null
foreach ($g in $recommended) {
    $m = Call GET "/trucks/matches?group_id=$($g.id)"
    if ($m.ok -and @($m.data).Count -gt 0) {
        $best = @($m.data)[0]
        $groupId = $g.id; $truckId = $best.truckId
        Write-Host "Group  : $groupId  ($($g.origin) -> $($g.destination), shipments: $($g.shipmentIds -join ', '))"
        Write-Host "Best truck: $truckId  (score $($best.matchingScore))"
        break
    } else {
        Write-Host "  $($g.id): no usable truck ($($m.code)) - trying next group"
    }
}
if (-not $groupId) { Write-Host "No Recommended group with a matching truck. Regenerate data (seed 42, replace true) and rerun." -ForegroundColor Yellow }

# ---------- STEP 4c/4d: assign, then assign again ----------
if ($groupId) {
    Line "STEP 4c - assign truck (expect 201)"
    $a = Call POST "/assignments" @{ truck_id = $truckId; group_id = $groupId }
    if ($a.ok) { Write-Host "SUCCESS: $($a.data.message)  AssignmentId: $($a.data.assignmentId)" -ForegroundColor Green }
    else { Write-Host "FAILED ($($a.code)): $($a.data)" -ForegroundColor Red }

    Line "STEP 4d - assign the same again (expect 409)"
    $a2 = Call POST "/assignments" @{ truck_id = $truckId; group_id = $groupId }
    if (-not $a2.ok -and $a2.code -eq 409) { Write-Host "BLOCKED as expected (409): $($a2.data)" -ForegroundColor Green }
    else { Write-Host "Unexpected result ($($a2.code)): $($a2.data)" -ForegroundColor Red }
}

# ---------- STEP 4e: dashboard ----------
Line "STEP 4e - dashboard"
$d = (Call GET "/dashboard").data
$d.metrics.PSObject.Properties | ForEach-Object { Write-Host ("  {0,-28} {1}" -f $_.Name, $_.Value) }
Write-Host "  recentMatches                $(@($d.recentMatches).Count) item(s)"
@($d.recentMatches) | ForEach-Object { Write-Host "    -> truck $($_.truckId) on $($_.groupId) to $($_.destination) (score $($_.score))" }

# ---------- STEP 6a: tick the simulation (done before return loads so trucks are on trips) ----------
Line "STEP 6a - advance simulation 3 x 60 minutes"
1..3 | ForEach-Object {
    $t = Call POST "/simulation/tick" @{ minutes = 60 }
    if ($t.ok) { Write-Host "Tick $_ done" } else { Write-Host "Tick $_ failed ($($t.code)): $($t.data)" -ForegroundColor Red }
}

# ---------- STEP 5: return loads ----------
Line "STEP 5a - search return loads"
$rl = Call POST "/return-loads/search" @{}
$matches = @($rl.data)
Write-Host "Return-load matches found: $($matches.Count)"
if ($rl.ok -and $matches.Count -gt 0) {
    $r = $matches[0]
    Write-Host "Best: truck $($r.truckId) can carry $($r.shipmentId) $($r.pickup) -> $($r.destination) (score $($r.matchingScore))"
    Line "STEP 5b - book that return load (expect 201)"
    $ra = Call POST "/return-loads/assign" @{ truck_id = $r.truckId; shipment_id = $r.shipmentId }
    if ($ra.ok) { Write-Host "SUCCESS: $($ra.data.message)" -ForegroundColor Green }
    else { Write-Host "FAILED ($($ra.code)): $($ra.data)" -ForegroundColor Red }
} else { Write-Host "No return loads right now (no trucks mid-trip yet). Rerun later." -ForegroundColor Yellow }

# ---------- STEP 6b: events ----------
Line "STEP 6b - recent stream events"
$ev = (Call GET "/simulation/events?limit=100").data
Write-Host "Streaming mode: $($ev.streaming.activeMode)"
$ev.events | Group-Object type | ForEach-Object { Write-Host ("  {0,-30} {1}" -f $_.Name, $_.Count) }

# ---------- STEP 7: safety ----------
Line "STEP 7 - safety demo"
$ships = @((Call GET "/shipments").data)
$food = $ships | Where-Object { $_.category -like "*Food*" -and -not $_.hazardous } | Select-Object -First 1
$haz  = $ships | Where-Object { $_.hazardous -eq $true } | Select-Object -First 1
if ($food -and $haz) {
    Write-Host "Food shipment     : $($food.id) ($($food.cargoName), $($food.category))"
    Write-Host "Hazardous shipment: $($haz.id) ($($haz.cargoName), $($haz.category))"
    $s = Call POST "/safety/check" @{ shipment_ids = @($food.id, $haz.id) }
    if ($s.ok) {
        $res = @($s.data)[0]
        $color = if ($res.status -eq "BLOCKED") { "Green" } else { "Yellow" }
        Write-Host "RESULT: $($res.status)" -ForegroundColor $color
        Write-Host "Reason: $($res.reason)"
    } else { Write-Host "Safety check failed ($($s.code)): $($s.data)" -ForegroundColor Red }
} else { Write-Host "Could not find both a food and a hazardous shipment." -ForegroundColor Yellow }

$review = $ships | Where-Object { $_.compatibilityStatus -eq "REVIEW_REQUIRED" } | Select-Object -First 1
if ($review) {
    Write-Host ""
    Write-Host "Unclassified/review example: $($review.id) ($($review.cargoName))"
    $s2 = Call POST "/safety/check" @{ shipment_ids = @($review.id) }
    if ($s2.ok) { Write-Host "RESULT: $(@($s2.data)[0].status)" -ForegroundColor Green }
}

Line "DONE - copy everything above and send it to Claude"
Write-Host "Use these IDs in your demo:  Group=$groupId  Truck=$truckId  Food=$($food.id)  Hazardous=$($haz.id)  Review=$($review.id)"
