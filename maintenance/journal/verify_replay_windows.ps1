param(
    [Parameter(Mandatory)]
    [string] $OutputDir
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-BatchCommand([string] $Command) {
    & cmd.exe /d /c $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Windows command failed ($LASTEXITCODE): $Command"
    }
}

$null = New-Item -ItemType Directory -Path $OutputDir
$target = (Resolve-Path -LiteralPath $OutputDir).Path
Write-Host "PowerShell $($PSVersionTable.PSVersion) on $([Environment]::OSVersion.VersionString)"
Invoke-BatchCommand 'py -3.12 --version'

$comparisonTarget = Join-Path $target 'comparison'
Expand-Archive -LiteralPath (Join-Path $PSScriptRoot 'replay-comparison-starter.zip') -DestinationPath $comparisonTarget
Push-Location -LiteralPath $comparisonTarget
try {
    Invoke-BatchCommand 'py -3.12 -BS -m maintenance.journal.examples.replay_run_demo > comparison.json'
    Invoke-BatchCommand 'py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --report > replay-comparison.html'
    Invoke-BatchCommand 'py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary manual > manual-summary.json'
    Invoke-BatchCommand 'py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary hold > hold-summary.json'
    $demo = Get-Content -LiteralPath comparison.json -Raw -Encoding utf8 | ConvertFrom-Json
    if ($demo.status -ne 'ok' -or $demo.hold_minus_exit_usd -ne '33.75') {
        throw 'Unexpected replay comparison.'
    }
    $reportHash = (Get-FileHash -LiteralPath replay-comparison.html -Algorithm SHA256).Hash
    if ($reportHash -ne 'b8aeb444440e6ee3915e95ad16bbb84c25d5e82b7b15fa5e3fbf9fa4ca392d17') {
        throw "Unexpected offline HTML SHA256: $reportHash"
    }
    foreach ($sample in @(
        @{ Name = 'manual'; Pnl = '3825' },
        @{ Name = 'hold'; Pnl = '7200' }
    )) {
        $summaryPath = "$($sample.Name)-summary.json"
        $summary = Get-Content -LiteralPath $summaryPath -Raw -Encoding utf8 | ConvertFrom-Json
        if ($summary.evidence.decision_sha256 -ne $demo.decision_sha256 -or
            $summary.source.snapshot_sha256 -ne $demo.snapshot_sha256 -or
            $summary.result.simulation.pnl_cents -ne $sample.Pnl) {
            throw "Unexpected replay summary: $summaryPath"
        }
    }
    Write-Host "Offline comparison $($demo.hold_minus_exit_usd) USD; report SHA256 $reportHash"
} finally {
    Pop-Location
}

$cases = @(
    @{ Name = 'decision-card-practice'; Trigger = $true; Exit = 'followed'; Hold = 'deviated'; ExitPnl = '-5600'; HoldPnl = '-8400' },
    @{ Name = 'decision-card-practice-transfer'; Trigger = $false; Exit = 'deviated'; Hold = 'followed'; ExitPnl = '2480'; HoldPnl = '-4650' }
)
foreach ($exercise in $cases) {
    $name = $exercise.Name
    $starter = Join-Path $PSScriptRoot "$name-starter.zip"
    $reveal = Join-Path $PSScriptRoot "$name-reveal.zip"
    Expand-Archive -LiteralPath $starter -DestinationPath $target
    Push-Location -LiteralPath (Join-Path $target $name)
    try {
        $card = Get-Content -LiteralPath card.json -Raw -Encoding utf8 | ConvertFrom-Json
        $card.source.reference = 'Synthetic exercise note'
        $card.source.takeaway = 'Queue the next open exit if the first close reaches the invalidation price.'
        $card | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath card.json -Encoding utf8NoBOM
        Invoke-BatchCommand 'py -3.12 -BS -m maintenance.journal.replay_decision_card fingerprint card.json decision.json > fingerprint.json'
        $pin = Get-Content -LiteralPath fingerprint.json -Raw -Encoding utf8 | ConvertFrom-Json
        if ($pin.card_sha256 -cnotmatch '^[a-f0-9]{64}$') {
            throw "Invalid card fingerprint: $name"
        }
        Copy-Item -LiteralPath $reveal -Destination reveal.zip
        foreach ($lane in @(
            @{ Choice = 'exit'; Adherence = $exercise.Exit; Kind = 'realized'; Pnl = $exercise.ExitPnl },
            @{ Choice = 'hold'; Adherence = $exercise.Hold; Kind = 'marked'; Pnl = $exercise.HoldPnl }
        )) {
            $lane.Choice | Set-Content -LiteralPath choice.txt -Encoding ascii
            $receiptPath = "$($lane.Choice)-result.json"
            Invoke-BatchCommand "py -3.12 -BS -m maintenance.journal.examples.decision_card_practice reveal.zip --expected-card-sha256 $($pin.card_sha256) < choice.txt > $receiptPath"
            $receipt = Get-Content -LiteralPath $receiptPath -Raw -Encoding utf8 | ConvertFrom-Json
            if ($receipt.card_sha256 -cne $pin.card_sha256 -or $receipt.practice.choice -ne $lane.Choice -or
                $receipt.process.trigger_observed -ne $exercise.Trigger -or $receipt.process.adherence -ne $lane.Adherence -or
                $receipt.simulated_pnl.kind -ne $lane.Kind -or $receipt.simulated_pnl.pnl_cents -ne $lane.Pnl) {
                throw "Unexpected decision-card result: $name / $($lane.Choice)"
            }
            Write-Host "$name / $($lane.Choice) $($lane.Adherence) $($lane.Kind) P/L cents $($lane.Pnl)"
        }
    } finally {
        Pop-Location
    }
}
