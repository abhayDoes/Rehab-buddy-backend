# Multi-stage build for production-ready Python FastAPI application
FROM python:3.11-slim as base

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/appuser \
    XDG_CACHE_HOME=/tmp

# Create app user with home directory for security & MediaPipe caches
RUN groupadd -r appuser && useradd -m -r -g appuser appuser

# Install system dependencies (including OpenCV / MediaPipe runtime libs)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq-dev \
    libgl1 \
    libglib2.0-0 \
    libxcb1 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libgomp1 \
    libegl1 \
    libgles2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies (force headless OpenCV so no GUI/X11 libs are required)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && (pip uninstall -y opencv-contrib-python opencv-python || true) \
    && pip install --no-cache-dir --force-reinstall "opencv-python-headless>=4.10.0.84"

# Copy application code
COPY --chown=appuser:appuser . .

# Create necessary directories with proper permissions
RUN mkdir -p /app/uploads/exercise_videos /app/models \
    && chown -R appuser:appuser /app

# Switch to non-root user
USER appuser

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health || exit 1

# Run with 1 worker so in-memory WebSocket/HTTP tracking sessions stay in one process
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
