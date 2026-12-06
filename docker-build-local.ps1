# =====================================================
# Local Docker Build & Test Script (PowerShell)
# =====================================================

$ErrorActionPreference = "Stop"

Write-Host "======================================" -ForegroundColor Green
Write-Host "RehabBuddy Local Docker Build" -ForegroundColor Green
Write-Host "======================================" -ForegroundColor Green
Write-Host ""

# Build the image
Write-Host "[INFO] Building Docker image..." -ForegroundColor Green
docker build -t rehabbuddy-backend:local -f Dockerfile .

Write-Host ""
Write-Host "[INFO] Docker image built successfully!" -ForegroundColor Green
Write-Host ""

# Stop and remove existing container if it exists
Write-Host "[INFO] Cleaning up existing container..." -ForegroundColor Green
docker stop rehabbuddy-backend-test 2>$null
docker rm rehabbuddy-backend-test 2>$null

# Run the container
Write-Host "[INFO] Starting container..." -ForegroundColor Green
docker run -d `
    --name rehabbuddy-backend-test `
    -p 8000:8000 `
    -e APP_ENV=development `
    -e DEBUG=true `
    -e DATABASE_URL=sqlite:///./rehab_buddy.db `
    rehabbuddy-backend:local

Write-Host ""
Write-Host "[INFO] Container started!" -ForegroundColor Green
Write-Host ""

# Wait for the service to be ready
Write-Host "[INFO] Waiting for service to start..." -ForegroundColor Yellow
Start-Sleep -Seconds 5

# Test health endpoint
Write-Host "[INFO] Testing health endpoint..." -ForegroundColor Green
try {
    $response = Invoke-WebRequest -Uri "http://localhost:8000/health" -UseBasicParsing
    Write-Host "Health check passed: $($response.StatusCode)" -ForegroundColor Green
} catch {
    Write-Host "[WARN] Health check failed: $_" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "======================================" -ForegroundColor Green
Write-Host "Local Docker Test Complete!" -ForegroundColor Green
Write-Host "======================================" -ForegroundColor Green
Write-Host ""
Write-Host "Application running at: http://localhost:8000" -ForegroundColor Cyan
Write-Host "API Docs: http://localhost:8000/docs" -ForegroundColor Cyan
Write-Host "Health Check: http://localhost:8000/health" -ForegroundColor Cyan
Write-Host ""
Write-Host "To view logs:" -ForegroundColor Yellow
Write-Host "  docker logs -f rehabbuddy-backend-test"
Write-Host ""
Write-Host "To stop:" -ForegroundColor Yellow
Write-Host "  docker stop rehabbuddy-backend-test"
Write-Host "  docker rm rehabbuddy-backend-test"
Write-Host ""
