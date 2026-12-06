#!/bin/bash

# =====================================================
# Local Docker Build & Test Script
# =====================================================

set -e

echo "======================================"
echo "RehabBuddy Local Docker Build"
echo "======================================"
echo ""

# Build the image
echo "[INFO] Building Docker image..."
docker build -t rehabbuddy-backend:local -f Dockerfile .

echo ""
echo "[INFO] Docker image built successfully!"
echo ""

# Run the container
echo "[INFO] Starting container..."
docker run -d \
    --name rehabbuddy-backend-test \
    -p 8000:8000 \
    -e APP_ENV=development \
    -e DEBUG=true \
    -e DATABASE_URL=sqlite:///./rehab_buddy.db \
    rehabbuddy-backend:local

echo ""
echo "[INFO] Container started!"
echo ""

# Wait for the service to be ready
echo "[INFO] Waiting for service to start..."
sleep 5

# Test health endpoint
echo "[INFO] Testing health endpoint..."
curl -f http://localhost:8000/health || echo "[WARN] Health check failed"

echo ""
echo "======================================"
echo "Local Docker Test Complete!"
echo "======================================"
echo ""
echo "Application running at: http://localhost:8000"
echo "API Docs: http://localhost:8000/docs"
echo "Health Check: http://localhost:8000/health"
echo ""
echo "To view logs:"
echo "  docker logs -f rehabbuddy-backend-test"
echo ""
echo "To stop:"
echo "  docker stop rehabbuddy-backend-test"
echo "  docker rm rehabbuddy-backend-test"
echo ""
