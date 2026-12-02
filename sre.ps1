<#
  Windows helper (same targets as the Makefile).
  Usage: .\sre.ps1 <up|down|clean|logs|ps|static|unit|validate|test-rules|test|smoke|smoke-quick|loadtest|gen|chaos <scenario>>
  Scenarios: fraud-down fraud-slow payments-errors db-down redis-down ledger-stall reset
#>
param([Parameter(Position = 0)][string]$Cmd = "help", [Parameter(Position = 1)][string]$Arg = "")

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$PromImg = "prom/prometheus:v2.55.1"
$AmImg = "prom/alertmanager:v0.27.0"
$Py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "python3" }

function Run($cmd) { Write-Host ">> $cmd" -ForegroundColor Cyan; Invoke-Expression $cmd; if ($LASTEXITCODE -ne 0) { throw "failed: $cmd" } }

switch ($Cmd) {
  "up"          { Run "docker compose up -d --build"
                  Write-Host "Grafana http://localhost:3000 (admin/admin) | Prometheus :9090 | Alertmanager :9093 | API http://localhost:8080 | Alert sink :5001/alerts" -ForegroundColor Green }
  "down"        { Run "docker compose down" }
  "clean"       { Run "docker compose down -v" }
  "logs"        { Run "docker compose logs -f --tail=50" }
  "ps"          { Run "docker compose ps" }
  "static"      { Run "$Py scripts/static_check.py" }
  "unit"        { Run "$Py -m unittest discover -s services/tests -v" }
  "validate"    { Run "docker run --rm --entrypoint promtool -v `"${PWD}/prometheus:/etc/prometheus:ro`" $PromImg check config /etc/prometheus/prometheus.yml"
                  Run "docker run --rm --entrypoint amtool -v `"${PWD}/alertmanager:/cfg:ro`" $AmImg check-config /cfg/alertmanager.yml" }
  "test-rules"  { Run "docker run --rm --entrypoint promtool -v `"${PWD}/prometheus:/etc/prometheus:ro`" $PromImg test rules /etc/prometheus/tests/rules_test.yml" }
  "test"        { & $PSCommandPath static; & $PSCommandPath unit; & $PSCommandPath validate; & $PSCommandPath test-rules }
  "smoke"       { Run "$Py scripts/smoke_test.py" }
  "smoke-quick" { Run "$Py scripts/smoke_test.py --quick" }
  "loadtest"    { Run "docker compose --profile loadtest run --rm k6" }
  "gen"         { Run "$Py scripts/gen_dashboards.py"; Run "$Py scripts/gen_k8s.py" }
  "chaos"       { Run "$Py scripts/chaos.py $Arg" }
  default       { Get-Content $PSCommandPath -TotalCount 5 }
}
