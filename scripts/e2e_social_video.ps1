<#
.SYNOPSIS
    Staged E2E test script for Coreflow Social Marketing uploaded MP4 videos (Facebook + Instagram).
    No secrets are stored in this file. Cookie jar is always deleted in finally on exit/failure.

.EXAMPLE
    .\scripts\e2e_social_video.ps1 -Stage discover
    .\scripts\e2e_social_video.ps1 -Stage upload -TenantId "<TENANT_UUID>" -DeptId "<DEPT_UUID>" -VideoFile "C:\path\to\reel_9x16.mp4"
    .\scripts\e2e_social_video.ps1 -Stage workflow -TenantId "<TENANT_UUID>" -DeptId "<DEPT_UUID>"
    .\scripts\e2e_social_video.ps1 -Stage run1 -TenantId "<TENANT_UUID>" -DeptId "<DEPT_UUID>"
    .\scripts\e2e_social_video.ps1 -Stage run2 -TenantId "<TENANT_UUID>" -DeptId "<DEPT_UUID>"
    .\scripts\e2e_social_video.ps1 -Stage reset
#>

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("discover", "upload", "workflow", "run1", "run2", "reset")]
    [string]$Stage,

    [string]$BaseUrl   = "http://127.0.0.1:8000",
    [string]$Origin    = "http://localhost:5173",
    [string]$TenantId  = "<YOUR_TENANT_UUID>",
    [string]$DeptId    = "<SOCIAL_MARKETING_DEPT_UUID>",
    [string]$VideoFile = "C:\path\to\test_reel_9x16.mp4"
)

$ErrorActionPreference = "Stop"
$COOKIE_JAR = "$env:TEMP\coreflow_e2e_cookies_$([guid]::NewGuid().ToString('N')).txt"
$STATE_FILE = "$env:TEMP\coreflow_e2e_state.json"

function Get-E2EState {
    if (Test-Path $STATE_FILE) {
        return (Get-Content $STATE_FILE -Raw | ConvertFrom-Json)
    }
    return [pscustomobject]@{
        tenant_id   = $null
        dept_id     = $null
        video_id    = $null
        workflow_id = $null
        run1_id     = $null
        run2_id     = $null
    }
}

function Save-E2EState($State) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($STATE_FILE, ($State | ConvertTo-Json -Depth 5), $utf8NoBom)
}

function Invoke-ApiJson {
    param(
        [string]$Method,
        [string]$Url,
        [object]$Body = $null,
        [string]$TenantHeader = $TenantId,
        [switch]$NoTenantHeader,
        [switch]$SaveCookies
    )
    $tmpBody = "$env:TEMP\cf_req_$([guid]::NewGuid().ToString('N')).json"
    $tmpOut  = "$env:TEMP\cf_res_$([guid]::NewGuid().ToString('N')).json"
    try {
        $argsList = @(
            "-s", "-X", $Method, $Url,
            "-H", "Origin: $Origin",
            "-H", "X-Requested-With: XMLHttpRequest",
            "-o", $tmpOut,
            "-w", "%{http_code}"
        )
        if (-not $NoTenantHeader -and $TenantHeader -and ($TenantHeader -notlike "<*>")) {
            $argsList += @("-H", "X-Tenant-ID: $TenantHeader")
        }
        if ($SaveCookies) {
            $argsList += @("-c", $COOKIE_JAR)
        } else {
            $argsList += @("-b", $COOKIE_JAR)
        }
        if ($null -ne $Body) {
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($tmpBody, ($Body | ConvertTo-Json -Depth 10 -Compress), $utf8NoBom)
            $argsList += @("-H", "Content-Type: application/json", "--data-binary", "@$tmpBody")
        }
        $code = & curl.exe @argsList
        $resp = if (Test-Path $tmpOut) { Get-Content $tmpOut -Raw } else { "" }
        Write-Host "[$code] $Method $Url"
        if ([int]$code -ge 400) {
            Write-Host "Error response (HTTP $code): $resp" -ForegroundColor Red
            throw "HTTP $code on $Method $Url"
        }
        if ($resp) { return ($resp | ConvertFrom-Json) }
        return $null
    } finally {
        Remove-Item $tmpBody, $tmpOut -ErrorAction SilentlyContinue
    }
}

function Invoke-LocalLogin {
    $email = Read-Host "Login email"
    $secPw = Read-Host "Login password" -AsSecureString
    $bstr  = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secPw)
    try {
        $plainPw = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        Invoke-ApiJson -Method POST -Url "$BaseUrl/auth/login" -Body @{ email = $email; password = $plainPw } -NoTenantHeader -SaveCookies | Out-Null
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        $plainPw = $null
    }
}

function Wait-ForPendingApproval {
    param(
        [string]$RunId,
        [int]$TimeoutSec = 120,
        [int]$IntervalSec = 4
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $list = @(Invoke-ApiJson -Method GET -Url "$BaseUrl/departments/$DeptId/approvals?status_filter=pending")
        $match = ($list | Where-Object { $_.run_id -eq $RunId } | Select-Object -First 1)
        if ($match) { return $match }
        $detail = Invoke-ApiJson -Method GET -Url "$BaseUrl/departments/$DeptId/runs/$RunId"
        if ($detail.status -in @("failed", "cancelled", "succeeded", "completed")) {
            throw "Run $RunId ended with status='$($detail.status)' before approval appeared (error=$($detail.error))."
        }
        Start-Sleep -Seconds $IntervalSec
    }
    throw "Timed out after ${TimeoutSec}s waiting for pending approval on run $RunId."
}

function Wait-ForRunTerminal {
    param(
        [string]$RunId,
        [int]$TimeoutSec = 300,
        [int]$IntervalSec = 4
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $detail = Invoke-ApiJson -Method GET -Url "$BaseUrl/departments/$DeptId/runs/$RunId"
        if ($detail.status -in @("succeeded", "completed", "failed", "cancelled")) {
            $detail.steps | ForEach-Object {
                Write-Host "  step $($_.node_id) [$($_.node_type)]: status=$($_.status) error=$($_.error) output=$($_.output | ConvertTo-Json -Compress)"
            }
            $failedSteps = @($detail.steps | Where-Object { $_.status -eq "failed" })
            if ($detail.status -eq "failed" -or $failedSteps.Count -gt 0) {
                throw "Run $RunId failed (run_status=$($detail.status), error=$($detail.error))."
            }
            return $detail
        }
        Start-Sleep -Seconds $IntervalSec
    }
    throw "Timed out after ${TimeoutSec}s waiting for run $RunId to reach terminal status."
}

if ($Stage -eq "reset") {
    Remove-Item $STATE_FILE -ErrorAction SilentlyContinue
    Write-Host "Cleared state file: $STATE_FILE"
    exit 0
}

$stInit = Get-E2EState
if (($TenantId -like "<*>" -or -not $TenantId) -and $stInit.PSObject.Properties["tenant_id"] -and $stInit.tenant_id) {
    $TenantId = [string]$stInit.tenant_id
}
if (($DeptId -like "<*>" -or -not $DeptId) -and $stInit.PSObject.Properties["dept_id"] -and $stInit.dept_id) {
    $DeptId = [string]$stInit.dept_id
}

if ($Stage -ne "discover" -and ($TenantId -like "<*>" -or $DeptId -like "<*>" -or -not $TenantId -or -not $DeptId)) {
    throw "Provide real -TenantId and -DeptId UUIDs (or run '.\scripts\e2e_social_video.ps1 -Stage discover' first to discover and save them)."
}

try {
    Invoke-LocalLogin

    switch ($Stage) {
        "discover" {
            $me = Invoke-ApiJson -Method GET -Url "$BaseUrl/current_user" -NoTenantHeader
            $tenants = @($me.tenants)
            $foundPairs = @()
            if ($tenants.Count -eq 0) {
                Write-Host "No tenants found for this account." -ForegroundColor Yellow
            }
            foreach ($t in $tenants) {
                Write-Host "Tenant: $($t.name) | id=$($t.id)" -ForegroundColor Cyan
                $depts = @(Invoke-ApiJson -Method GET -Url "$BaseUrl/departments" -TenantHeader $t.id)
                $mkt = @($depts | Where-Object { $_.department_type -eq "marketing" })
                if ($mkt.Count -eq 0) {
                    Write-Host "  (no marketing department in this tenant)" -ForegroundColor Yellow
                } else {
                    foreach ($d in $mkt) {
                        Write-Host "  Department: $($d.name) | id=$($d.id)" -ForegroundColor Green
                        $foundPairs += [pscustomobject]@{ tenant_id = [string]$t.id; dept_id = [string]$d.id }
                    }
                }
            }
            if ($foundPairs.Count -eq 1) {
                $st = Get-E2EState
                $st | Add-Member -NotePropertyName tenant_id -NotePropertyValue $foundPairs[0].tenant_id -Force
                $st | Add-Member -NotePropertyName dept_id   -NotePropertyValue $foundPairs[0].dept_id   -Force
                Save-E2EState $st
                Write-Host "Saved tenant_id and dept_id to $STATE_FILE (explicit -TenantId/-DeptId still override)." -ForegroundColor Green
            } elseif ($foundPairs.Count -gt 1) {
                Write-Host "Multiple marketing departments found. Pass -TenantId and -DeptId explicitly on -Stage upload to choose one." -ForegroundColor Yellow
            }
        }

        "upload" {
            if (-not (Test-Path $VideoFile)) { throw "Video file not found: $VideoFile" }
            $upOut = "$env:TEMP\cf_upload_$([guid]::NewGuid().ToString('N')).json"
            try {
                $upCode = & curl.exe -s -b $COOKIE_JAR -X POST "$BaseUrl/departments/$DeptId/social-videos" `
                    -H "Origin: $Origin" `
                    -H "X-Requested-With: XMLHttpRequest" `
                    -H "X-Tenant-ID: $TenantId" `
                    -F "file=@$VideoFile;type=video/mp4" `
                    -o $upOut -w "%{http_code}"
                $upRaw = if (Test-Path $upOut) { Get-Content $upOut -Raw } else { "" }
                Write-Host "[$upCode] POST $BaseUrl/departments/$DeptId/social-videos"
                if ([int]$upCode -ge 400) {
                    Write-Host "Upload error (HTTP $upCode): $upRaw" -ForegroundColor Red
                    throw "Upload failed (HTTP $upCode)"
                }
                $video = ($upRaw | ConvertFrom-Json)
            } finally {
                Remove-Item $upOut -ErrorAction SilentlyContinue
            }
            $st = Get-E2EState
            $st | Add-Member -NotePropertyName tenant_id -NotePropertyValue $TenantId -Force
            $st | Add-Member -NotePropertyName dept_id   -NotePropertyValue $DeptId   -Force
            $st | Add-Member -NotePropertyName video_id  -NotePropertyValue $video.id -Force
            Save-E2EState $st
            Write-Host "Saved video_id=$($video.id) status=$($video.status) to $STATE_FILE" -ForegroundColor Green
        }

        "workflow" {
            $st = Get-E2EState
            if (-not $st.video_id) { throw "video_id missing in $STATE_FILE. Run -Stage upload first." }
            $wfPayload = @{
                name        = "E2E Own Video Test $(Get-Date -Format 'HHmmss')"
                description = "Manual E2E test for uploaded MP4 on Facebook + Instagram"
                definition  = @{
                    trigger = @{ type = "manual" }
                    nodes   = @(
                        @{ id = "agent_1"; type = "agent"; label = "Draft Caption"; prompt = "Write a short 1-sentence caption for our test video." }
                        @{ id = "approval_1"; type = "approval"; label = "Review Video & Caption"; role = "reviewer" }
                        @{
                            id     = "act_fb"
                            type   = "action"
                            label  = "Publish to Facebook"
                            action = "facebook.create_post"
                            params = @{
                                video_source   = "uploaded"
                                selection_mode = "specific"
                                video_id       = $st.video_id
                                message        = "{{agent_1.text}}"
                            }
                        }
                        @{
                            id     = "act_ig"
                            type   = "action"
                            label  = "Publish to Instagram"
                            action = "instagram.create_post"
                            params = @{
                                video_source   = "uploaded"
                                selection_mode = "specific"
                                video_id       = $st.video_id
                                caption        = "{{agent_1.text}}"
                            }
                        }
                    )
                    edges   = @(
                        @{ source = "agent_1"; target = "approval_1" }
                        @{ source = "approval_1"; target = "act_fb" }
                        @{ source = "act_fb"; target = "act_ig" }
                    )
                }
            }
            $wf = Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows" -Body $wfPayload
            $st.workflow_id = $wf.id
            Save-E2EState $st

            $evalRes = Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows/$($wf.id)/eval"
            if (-not $evalRes.passed) {
                $reasons = @($evalRes.checks | Where-Object { -not $_.passed } | ForEach-Object { "$($_.name): $($_.detail)" })
                throw "Workflow eval failed: $($reasons -join '; ')"
            }
            Write-Host "Eval passed (score=$($evalRes.score))"
            Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows/$($wf.id)/submit-review" | Out-Null
            Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows/$($wf.id)/activate" | Out-Null
            Write-Host "Saved workflow_id=$($wf.id) (ACTIVE) to $STATE_FILE" -ForegroundColor Green
        }

        "run1" {
            $st = Get-E2EState
            if (-not $st.workflow_id) { throw "workflow_id missing in $STATE_FILE. Run -Stage workflow first." }
            $run1 = Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows/$($st.workflow_id)/run-now" -Body @{ input = @{} }
            $st.run1_id = $run1.id
            Save-E2EState $st

            $app1 = Wait-ForPendingApproval -RunId $run1.id
            Write-Host "Approval #1=$($app1.id) preview=$($app1.payload.social_video_preview | ConvertTo-Json -Compress)"
            Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/approvals/$($app1.id)/decide" -Body @{ decision = "approve" } | Out-Null

            $r1 = Wait-ForRunTerminal -RunId $run1.id
            Write-Host "Run #1 finished cleanly: status=$($r1.status)" -ForegroundColor Green
        }

        "run2" {
            $st = Get-E2EState
            if (-not $st.workflow_id) { throw "workflow_id missing in $STATE_FILE. Run -Stage workflow first." }
            $run2 = Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/workflows/$($st.workflow_id)/run-now" -Body @{ input = @{} }
            $st.run2_id = $run2.id
            Save-E2EState $st

            $app2 = Wait-ForPendingApproval -RunId $run2.id
            Invoke-ApiJson -Method POST -Url "$BaseUrl/departments/$DeptId/approvals/$($app2.id)/decide" -Body @{ decision = "approve" } | Out-Null

            $r2 = Wait-ForRunTerminal -RunId $run2.id
            Write-Host "Run #2 finished: status=$($r2.status) (verify act_fb & act_ig show status=skipped and 'skipped: already published')" -ForegroundColor Green
        }
    }
} finally {
    Remove-Item $COOKIE_JAR -ErrorAction SilentlyContinue
}
