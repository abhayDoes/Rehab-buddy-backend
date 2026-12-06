# RehabBuddy Backend - Deployment Guide

## 📋 Table of Contents
- [Quick Start](#quick-start)
- [Local Development](#local-development)
- [Docker Deployment](#docker-deployment)
- [AWS Production Deployment](#aws-production-deployment)
- [Environment Configuration](#environment-configuration)
- [Monitoring & Logging](#monitoring--logging)
- [Troubleshooting](#troubleshooting)

---

## 🚀 Quick Start

### Prerequisites
- Python 3.11+
- Docker Desktop (for containerized deployment)
- AWS CLI (for cloud deployment)

### Local Development (Python Virtual Environment)
```bash
# Install dependencies
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Set environment variables
cp .env.example .env
# Edit .env with your values

# Run the server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Access:
- API: http://localhost:8000
- Docs: http://localhost:8000/docs
- Health: http://localhost:8000/health

---

## 🐳 Docker Deployment

### Option 1: Single Container (Quick Test)

**Linux/Mac:**
```bash
chmod +x docker-build-local.sh
./docker-build-local.sh
```

**Windows:**
```powershell
.\docker-build-local.ps1
```

This will:
1. Build Docker image
2. Start container on port 8000
3. Test health endpoint
4. Display access URLs

### Option 2: Docker Compose (Full Stack)

```bash
# Start all services
docker-compose up -d

# View logs
docker-compose logs -f backend

# Stop services
docker-compose down
```

Services included:
- ✅ FastAPI Backend (port 8000)
- ✅ Nginx Reverse Proxy (port 80)
- ✅ PostgreSQL Database (optional)
- ✅ Redis Cache (optional)

### Docker Commands Reference

```bash
# Build image
docker build -t rehabbuddy-backend:latest .

# Run container
docker run -d \
    --name rehabbuddy-backend \
    -p 8000:8000 \
    -e APP_ENV=production \
    rehabbuddy-backend:latest

# View logs
docker logs -f rehabbuddy-backend

# Stop container
docker stop rehabbuddy-backend
docker rm rehabbuddy-backend

# Access container shell
docker exec -it rehabbuddy-backend /bin/bash
```

---

## ☁️ AWS Production Deployment

### Prerequisites
1. **AWS CLI configured**
   ```bash
   aws configure
   ```

2. **Required permissions**:
   - ECS, ECR, CloudFormation
   - VPC, RDS, EFS, IAM
   - CloudWatch Logs

3. **Environment variables set**:
   ```bash
   export FIREBASE_PROJECT_ID=your-project-id
   export GEMINI_API_KEY=your-api-key
   export SECRET_KEY=$(openssl rand -hex 32)
   ```

### Automated Deployment

**Linux/Mac:**
```bash
cd aws
chmod +x deploy.sh
./deploy.sh
```

**Windows:**
```powershell
cd aws
.\deploy.ps1 -Environment production -Region us-east-1
```

### What Gets Deployed

The automated script creates:
1. ✅ **VPC** with public/private subnets
2. ✅ **ECR Repository** for Docker images
3. ✅ **ECS Fargate Cluster** with auto-scaling
4. ✅ **Application Load Balancer** with health checks
5. ✅ **RDS PostgreSQL** database
6. ✅ **EFS** file system for uploads
7. ✅ **CloudWatch** logging and monitoring
8. ✅ **Security Groups** with proper isolation
9. ✅ **IAM Roles** with minimal permissions

### Deployment Output

After successful deployment:
```
=====================================
Deployment Complete!
=====================================

Application URL: http://prod-alb-123456.us-east-1.elb.amazonaws.com
API Docs: http://prod-alb-123456.us-east-1.elb.amazonaws.com/docs
Health Check: http://prod-alb-123456.us-east-1.elb.amazonaws.com/health
```

### Manual Deployment Steps

If you prefer manual control:

1. **Build and push Docker image:**
```bash
# Get AWS account ID
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
AWS_REGION=us-east-1

# Login to ECR
aws ecr get-login-password --region $AWS_REGION | \
    docker login --username AWS --password-stdin \
    $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com

# Build and push
docker build -t rehabbuddy-backend:latest .
docker tag rehabbuddy-backend:latest \
    $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend:latest
docker push $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend:latest
```

2. **Deploy CloudFormation stack:**
```bash
cd aws
aws cloudformation create-stack \
    --stack-name production-rehabbuddy-stack \
    --template-body file://cloudformation-template.yaml \
    --parameters \
        ParameterKey=Environment,ParameterValue=production \
        ParameterKey=ContainerImage,ParameterValue=$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend:latest \
        ParameterKey=FirebaseProjectId,ParameterValue=$FIREBASE_PROJECT_ID \
        ParameterKey=GeminiApiKey,ParameterValue=$GEMINI_API_KEY \
        ParameterKey=SecretKey,ParameterValue=$SECRET_KEY \
    --capabilities CAPABILITY_IAM \
    --region $AWS_REGION
```

3. **Wait for completion:**
```bash
aws cloudformation wait stack-create-complete \
    --stack-name production-rehabbuddy-stack \
    --region $AWS_REGION
```

---

## ⚙️ Environment Configuration

### Required Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `APP_ENV` | Environment name | `production` |
| `SECRET_KEY` | App secret key | Generated 32-byte hex |
| `FIREBASE_PROJECT_ID` | Firebase project | `rehabbuddy-prod` |
| `FIREBASE_CREDENTIALS_JSON` | Firebase service account | JSON string |
| `GEMINI_API_KEY` | Google Gemini API | `AI...` |
| `DATABASE_URL` | Database connection | `postgresql://...` |

### Optional Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DEBUG` | Debug mode | `false` |
| `CORS_ORIGINS` | Allowed origins | `*` |
| `MAX_UPLOAD_SIZE_MB` | Max upload size | `100` |
| `LOG_LEVEL` | Logging level | `INFO` |

### AWS Secrets Manager (Recommended)

Store sensitive data securely:

```bash
# Create secrets
aws secretsmanager create-secret \
    --name rehabbuddy/SECRET_KEY \
    --secret-string "$(openssl rand -hex 32)" \
    --region us-east-1

aws secretsmanager create-secret \
    --name rehabbuddy/FIREBASE_CREDENTIALS \
    --secret-string file://firebase-credentials.json \
    --region us-east-1

aws secretsmanager create-secret \
    --name rehabbuddy/GEMINI_API_KEY \
    --secret-string "your-api-key" \
    --region us-east-1

# Retrieve secrets
aws secretsmanager get-secret-value \
    --secret-id rehabbuddy/SECRET_KEY \
    --query SecretString \
    --output text
```

---

## 📊 Monitoring & Logging

### CloudWatch Logs

**View real-time logs:**
```bash
# Backend logs
aws logs tail /ecs/production-rehabbuddy-backend --follow

# Filter by error
aws logs tail /ecs/production-rehabbuddy-backend \
    --filter-pattern "ERROR" \
    --follow
```

**Query logs:**
```bash
# Last 1 hour
aws logs tail /ecs/production-rehabbuddy-backend --since 1h

# Specific time range
aws logs tail /ecs/production-rehabbuddy-backend \
    --since "2024-01-01T00:00:00" \
    --until "2024-01-01T23:59:59"
```

### Health Checks

**Application health:**
```bash
curl http://<ALB_URL>/health

# Expected response:
{
  "status": "ok",
  "service": "RehabBuddy Backend",
  "env": "production",
  "firebaseConfigured": true
}
```

**ECS service health:**
```bash
aws ecs describe-services \
    --cluster production-rehabbuddy-cluster \
    --services production-rehabbuddy-service \
    --query 'services[0].{Status:status,Running:runningCount,Desired:desiredCount,Health:healthCheckGracePeriodSeconds}'
```

### Metrics to Monitor

- **CPU Utilization**: Target < 70%
- **Memory Utilization**: Target < 80%
- **Request Count**: Track traffic patterns
- **Response Time**: p50, p95, p99
- **Error Rate**: 5xx errors
- **Active Connections**: Concurrent requests

### Setting Up Alarms

```bash
# High CPU alarm
aws cloudwatch put-metric-alarm \
    --alarm-name rehabbuddy-high-cpu \
    --alarm-description "CPU exceeds 80%" \
    --metric-name CPUUtilization \
    --namespace AWS/ECS \
    --statistic Average \
    --period 300 \
    --threshold 80 \
    --comparison-operator GreaterThanThreshold \
    --evaluation-periods 2

# High memory alarm
aws cloudwatch put-metric-alarm \
    --alarm-name rehabbuddy-high-memory \
    --alarm-description "Memory exceeds 80%" \
    --metric-name MemoryUtilization \
    --namespace AWS/ECS \
    --statistic Average \
    --period 300 \
    --threshold 80 \
    --comparison-operator GreaterThanThreshold \
    --evaluation-periods 2
```

---

## 🔄 Updates & Rollbacks

### Deploy New Version

```bash
# Build new image with version tag
docker build -t rehabbuddy-backend:v1.1 .

# Push to ECR
docker tag rehabbuddy-backend:v1.1 $ECR_REPO:v1.1
docker push $ECR_REPO:v1.1

# Update ECS service
aws ecs update-service \
    --cluster production-rehabbuddy-cluster \
    --service production-rehabbuddy-service \
    --force-new-deployment
```

### Rollback to Previous Version

```bash
# List task definitions
aws ecs list-task-definitions \
    --family-prefix production-rehabbuddy-backend \
    --sort DESC \
    --max-items 10

# Update to specific revision
aws ecs update-service \
    --cluster production-rehabbuddy-cluster \
    --service production-rehabbuddy-service \
    --task-definition production-rehabbuddy-backend:5
```

---

## 🐛 Troubleshooting

### Container Won't Start

**Check task status:**
```bash
aws ecs describe-tasks \
    --cluster production-rehabbuddy-cluster \
    --tasks <TASK_ARN>
```

**View startup logs:**
```bash
aws logs tail /ecs/production-rehabbuddy-backend \
    --since 5m \
    --follow
```

**Common causes:**
- Missing environment variables
- Incorrect IAM permissions
- Health check failures
- Port conflicts

### Database Connection Issues

**Verify security group:**
```bash
# Check if ECS can reach RDS
aws ec2 describe-security-groups \
    --filters "Name=group-name,Values=*rds*"
```

**Test connection from task:**
```bash
aws ecs execute-command \
    --cluster production-rehabbuddy-cluster \
    --task <TASK_ARN> \
    --container rehabbuddy-backend \
    --interactive \
    --command "/bin/bash"

# Inside container:
psql $DATABASE_URL
```

### High Memory Usage

**Check task metrics:**
```bash
aws cloudwatch get-metric-statistics \
    --namespace AWS/ECS \
    --metric-name MemoryUtilization \
    --dimensions Name=ServiceName,Value=production-rehabbuddy-service \
    --start-time 2024-01-01T00:00:00Z \
    --end-time 2024-01-01T23:59:59Z \
    --period 3600 \
    --statistics Average
```

**Solutions:**
- Increase task memory
- Optimize code (reduce memory leaks)
- Scale out (add more tasks)

### EFS Mount Failures

**Check mount targets:**
```bash
aws efs describe-mount-targets \
    --file-system-id <EFS_ID>
```

**Verify IAM permissions:**
```bash
# Task role must have:
- elasticfilesystem:ClientMount
- elasticfilesystem:ClientWrite
```

---

## 🧹 Cleanup

### Stop Local Docker

```bash
# Stop container
docker stop rehabbuddy-backend-test
docker rm rehabbuddy-backend-test

# Or with docker-compose
docker-compose down
```

### Delete AWS Resources

```bash
# Delete CloudFormation stack (removes most resources)
aws cloudformation delete-stack \
    --stack-name production-rehabbuddy-stack \
    --region us-east-1

# Wait for deletion
aws cloudformation wait stack-delete-complete \
    --stack-name production-rehabbuddy-stack \
    --region us-east-1

# Delete ECR repository
aws ecr delete-repository \
    --repository-name rehabbuddy-backend \
    --force \
    --region us-east-1

# Delete secrets
aws secretsmanager delete-secret \
    --secret-id rehabbuddy/SECRET_KEY \
    --force-delete-without-recovery

aws secretsmanager delete-secret \
    --secret-id rehabbuddy/FIREBASE_CREDENTIALS \
    --force-delete-without-recovery
```

---

## 📚 Additional Resources

### Documentation
- [AWS README](aws/README.md) - Detailed AWS deployment guide
- [CloudFormation Template](aws/cloudformation-template.yaml) - Infrastructure definition
- [Task Definition](aws/task-definition.json) - ECS configuration

### Deployment Scripts
- [deploy.sh](aws/deploy.sh) - Bash deployment script
- [deploy.ps1](aws/deploy.ps1) - PowerShell deployment script
- [docker-build-local.sh](docker-build-local.sh) - Local Docker test

### External Links
- [FastAPI Documentation](https://fastapi.tiangolo.com/)
- [AWS ECS Best Practices](https://docs.aws.amazon.com/AmazonECS/latest/bestpracticesguide/)
- [Docker Best Practices](https://docs.docker.com/develop/dev-best-practices/)

---

## 🤝 Support

For deployment issues:
1. Check this guide and `aws/README.md`
2. Review CloudWatch logs
3. Verify environment variables
4. Check AWS service quotas
5. Contact the development team

---

**Last Updated**: December 2026  
**Version**: 1.0.0
