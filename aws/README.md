# RehabBuddy Backend - AWS Deployment Guide

## 📋 Overview

This directory contains all the necessary files and configurations to deploy the RehabBuddy backend to AWS using:
- **ECS Fargate**: Containerized application hosting
- **Application Load Balancer**: Traffic distribution and SSL termination
- **RDS PostgreSQL**: Managed database service
- **EFS**: Shared file storage for uploads
- **ECR**: Container image registry
- **CloudFormation**: Infrastructure as Code

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        Internet                             │
└─────────────────┬───────────────────────────────────────────┘
                  │
         ┌────────▼────────┐
         │   Route 53      │ (Optional - DNS)
         └────────┬────────┘
                  │
         ┌────────▼────────┐
         │  CloudFront     │ (Optional - CDN)
         └────────┬────────┘
                  │
         ┌────────▼────────┐
         │      ALB        │ (Load Balancer)
         │   Port 80/443   │
         └────────┬────────┘
                  │
    ┌─────────────┴─────────────┐
    │         VPC               │
    │  ┌─────────────────────┐  │
    │  │   Public Subnets    │  │
    │  │  (NAT Gateway)      │  │
    │  └─────────┬───────────┘  │
    │            │               │
    │  ┌─────────▼───────────┐  │
    │  │   Private Subnets   │  │
    │  │                     │  │
    │  │  ┌──────────────┐   │  │
    │  │  │  ECS Fargate │   │  │
    │  │  │   Tasks      │   │  │
    │  │  │  (Backend)   │   │  │
    │  │  └──────┬───────┘   │  │
    │  │         │           │  │
    │  │    ┌────▼────┐      │  │
    │  │    │   EFS   │      │  │
    │  │    │(Uploads)│      │  │
    │  │    └─────────┘      │  │
    │  │         │           │  │
    │  │    ┌────▼────┐      │  │
    │  │    │   RDS   │      │  │
    │  │    │PostgreSQL│     │  │
    │  │    └─────────┘      │  │
    │  └─────────────────────┘  │
    └───────────────────────────┘
```

---

## 📁 Files Description

### Core Files
- **`Dockerfile`**: Multi-stage Docker build configuration
- **`docker-compose.yml`**: Local development with Docker
- **`.dockerignore`**: Files to exclude from Docker build
- **`.env.example`**: Environment variables template

### AWS Deployment
- **`cloudformation-template.yaml`**: Complete infrastructure definition
- **`task-definition.json`**: ECS task configuration
- **`deploy.sh`**: Bash deployment script
- **`deploy.ps1`**: PowerShell deployment script
- **`README.md`**: This file

### Nginx Configuration
- **`nginx/nginx.conf`**: Reverse proxy configuration

---

## 🚀 Prerequisites

### Required Tools
1. **AWS CLI** (v2.x or later)
   ```bash
   # Install on Windows
   choco install awscli
   
   # Install on macOS
   brew install awscli
   
   # Install on Linux
   curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip"
   unzip awscliv2.zip
   sudo ./aws/install
   ```

2. **Docker** (20.10 or later)
   - [Docker Desktop](https://www.docker.com/products/docker-desktop)

3. **AWS Account** with appropriate permissions

### AWS Configuration
```bash
aws configure
# Enter:
# - AWS Access Key ID
# - AWS Secret Access Key
# - Default region (e.g., us-east-1)
# - Default output format (json)
```

### Required Permissions
Your AWS user/role needs:
- ECS (Full access)
- ECR (Full access)
- CloudFormation (Full access)
- VPC (Create/Modify)
- RDS (Create/Modify)
- EFS (Create/Modify)
- IAM (Create roles/policies)
- CloudWatch Logs (Create/Write)
- Secrets Manager (Read/Write)

---

## ⚙️ Configuration

### 1. Set Environment Variables

**On Linux/macOS:**
```bash
export AWS_REGION=us-east-1
export ENVIRONMENT=production
export FIREBASE_PROJECT_ID=your-firebase-project-id
export GEMINI_API_KEY=your-gemini-api-key
export SECRET_KEY=$(openssl rand -hex 32)
```

**On Windows (PowerShell):**
```powershell
$env:AWS_REGION = "us-east-1"
$env:ENVIRONMENT = "production"
$env:FIREBASE_PROJECT_ID = "your-firebase-project-id"
$env:GEMINI_API_KEY = "your-gemini-api-key"
$env:SECRET_KEY = "your-secret-key"
```

### 2. Create `.env` File
```bash
cp .env.example .env
# Edit .env with your actual values
```

### 3. Store Secrets in AWS Secrets Manager (Recommended)
```bash
# Secret Key
aws secretsmanager create-secret \
    --name rehabbuddy/SECRET_KEY \
    --secret-string "your-super-secret-key" \
    --region us-east-1

# Firebase Project ID
aws secretsmanager create-secret \
    --name rehabbuddy/FIREBASE_PROJECT_ID \
    --secret-string "your-firebase-project-id" \
    --region us-east-1

# Firebase Credentials (JSON)
aws secretsmanager create-secret \
    --name rehabbuddy/FIREBASE_CREDENTIALS \
    --secret-string file://firebase-credentials.json \
    --region us-east-1

# Gemini API Key
aws secretsmanager create-secret \
    --name rehabbuddy/GEMINI_API_KEY \
    --secret-string "your-gemini-api-key" \
    --region us-east-1

# Database URL (will be generated by CloudFormation)
aws secretsmanager create-secret \
    --name rehabbuddy/DATABASE_URL \
    --secret-string "postgresql://user:pass@host:5432/db" \
    --region us-east-1
```

---

## 🚀 Deployment Options

### Option 1: Automated Deployment (Recommended)

**Using Bash (Linux/macOS):**
```bash
cd aws
chmod +x deploy.sh
./deploy.sh
```

**Using PowerShell (Windows):**
```powershell
cd aws
.\deploy.ps1 -Environment production -Region us-east-1
```

The script will:
1. ✅ Check prerequisites
2. ✅ Create ECR repository
3. ✅ Build Docker image
4. ✅ Push image to ECR
5. ✅ Deploy CloudFormation stack
6. ✅ Update ECS service
7. ✅ Display deployment URL

### Option 2: Manual Deployment

#### Step 1: Build and Push Docker Image
```bash
# Get AWS Account ID
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
AWS_REGION=us-east-1

# Login to ECR
aws ecr get-login-password --region $AWS_REGION | \
    docker login --username AWS --password-stdin \
    $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com

# Build image
docker build -t rehabbuddy-backend:latest ../

# Tag image
docker tag rehabbuddy-backend:latest \
    $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend:latest

# Push image
docker push $AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend:latest
```

#### Step 2: Deploy CloudFormation Stack
```bash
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

# Wait for completion
aws cloudformation wait stack-create-complete \
    --stack-name production-rehabbuddy-stack \
    --region $AWS_REGION
```

#### Step 3: Get Deployment URL
```bash
aws cloudformation describe-stacks \
    --stack-name production-rehabbuddy-stack \
    --query 'Stacks[0].Outputs[?OutputKey==`LoadBalancerURL`].OutputValue' \
    --output text \
    --region $AWS_REGION
```

### Option 3: Docker Compose (Local Testing)

```bash
cd backend
docker-compose up -d

# View logs
docker-compose logs -f

# Stop services
docker-compose down
```

---

## 🔧 Post-Deployment Configuration

### 1. Configure Domain (Optional)
1. Register domain in Route 53
2. Create SSL certificate in ACM
3. Update ALB listener to use HTTPS
4. Add domain to CORS_ORIGINS

### 2. Configure Auto Scaling
The CloudFormation template includes auto-scaling based on CPU:
- Min: 2 tasks
- Max: 10 tasks
- Target CPU: 70%

Modify in `cloudformation-template.yaml`:
```yaml
AutoScalingTarget:
  Properties:
    MaxCapacity: 10  # Change this
    MinCapacity: 2   # Change this
```

### 3. Enable CloudWatch Alarms
```bash
# CPU Utilization Alarm
aws cloudwatch put-metric-alarm \
    --alarm-name rehabbuddy-high-cpu \
    --alarm-description "Alert when CPU exceeds 80%" \
    --metric-name CPUUtilization \
    --namespace AWS/ECS \
    --statistic Average \
    --period 300 \
    --threshold 80 \
    --comparison-operator GreaterThanThreshold

# Memory Utilization Alarm
aws cloudwatch put-metric-alarm \
    --alarm-name rehabbuddy-high-memory \
    --alarm-description "Alert when memory exceeds 80%" \
    --metric-name MemoryUtilization \
    --namespace AWS/ECS \
    --statistic Average \
    --period 300 \
    --threshold 80 \
    --comparison-operator GreaterThanThreshold
```

### 4. Database Migration
```bash
# Connect to ECS task
aws ecs execute-command \
    --cluster production-rehabbuddy-cluster \
    --task <TASK_ID> \
    --container rehabbuddy-backend \
    --interactive \
    --command "/bin/bash"

# Inside container, run migrations
python -m alembic upgrade head
```

---

## 📊 Monitoring and Logging

### View Logs
```bash
# CloudWatch Logs
aws logs tail /ecs/production-rehabbuddy-backend --follow

# ECS Service Events
aws ecs describe-services \
    --cluster production-rehabbuddy-cluster \
    --services production-rehabbuddy-service \
    --query 'services[0].events[:5]'
```

### Metrics Dashboard
Access CloudWatch metrics:
1. Go to AWS Console → CloudWatch → Dashboards
2. View ECS cluster metrics
3. Monitor:
   - CPU Utilization
   - Memory Utilization
   - Request count
   - Response time
   - Error rate

### Health Checks
```bash
# Application health
curl http://<ALB_URL>/health

# ECS task health
aws ecs describe-tasks \
    --cluster production-rehabbuddy-cluster \
    --tasks <TASK_ARN> \
    --query 'tasks[0].healthStatus'
```

---

## 🔄 Updates and Rollbacks

### Deploy New Version
```bash
# Build and push new image
./deploy.sh

# Or update manually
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
    --sort DESC

# Update service to previous task definition
aws ecs update-service \
    --cluster production-rehabbuddy-cluster \
    --service production-rehabbuddy-service \
    --task-definition production-rehabbuddy-backend:<PREVIOUS_REVISION>
```

---

## 💰 Cost Estimation

### Monthly Costs (us-east-1)
| Service | Configuration | Estimated Cost |
|---------|--------------|----------------|
| ECS Fargate | 2 tasks (1 vCPU, 2GB) | ~$30 |
| RDS PostgreSQL | db.t3.micro | ~$15 |
| ALB | Standard | ~$20 |
| EFS | 10GB | ~$3 |
| Data Transfer | 100GB | ~$9 |
| CloudWatch Logs | 5GB | ~$3 |
| **Total** | | **~$80/month** |

> Costs may vary based on usage. Use [AWS Pricing Calculator](https://calculator.aws/) for accurate estimates.

---

## 🛡️ Security Best Practices

### Implemented
- ✅ VPC with public/private subnets
- ✅ Security groups with least privilege
- ✅ Encrypted EFS and RDS
- ✅ Secrets in AWS Secrets Manager
- ✅ Non-root container user
- ✅ Read-only root filesystem (where possible)
- ✅ CloudWatch logging enabled
- ✅ ECR image scanning

### Recommended Additions
- [ ] Enable AWS WAF on ALB
- [ ] Configure AWS Shield for DDoS protection
- [ ] Set up GuardDuty for threat detection
- [ ] Enable VPC Flow Logs
- [ ] Configure AWS Config for compliance
- [ ] Set up AWS Inspector for vulnerability scanning
- [ ] Implement IAM access analyzer
- [ ] Enable MFA for AWS accounts

---

## 🧹 Cleanup

### Delete All Resources
```bash
# Delete CloudFormation stack (this removes most resources)
aws cloudformation delete-stack \
    --stack-name production-rehabbuddy-stack \
    --region us-east-1

# Wait for deletion
aws cloudformation wait stack-delete-complete \
    --stack-name production-rehabbuddy-stack \
    --region us-east-1

# Delete ECR images and repository
aws ecr batch-delete-image \
    --repository-name rehabbuddy-backend \
    --image-ids imageTag=latest

aws ecr delete-repository \
    --repository-name rehabbuddy-backend \
    --force

# Delete secrets
aws secretsmanager delete-secret \
    --secret-id rehabbuddy/SECRET_KEY \
    --force-delete-without-recovery

aws secretsmanager delete-secret \
    --secret-id rehabbuddy/FIREBASE_CREDENTIALS \
    --force-delete-without-recovery
```

---

## 🐛 Troubleshooting

### Common Issues

#### 1. Task fails to start
**Check:**
```bash
# View task details
aws ecs describe-tasks \
    --cluster production-rehabbuddy-cluster \
    --tasks <TASK_ARN>

# Check logs
aws logs tail /ecs/production-rehabbuddy-backend --follow
```

**Common causes:**
- Missing environment variables
- Incorrect IAM permissions
- Health check failures
- Port conflicts

#### 2. Can't connect to RDS
**Check:**
- Security group allows ECS → RDS on port 5432
- RDS is in private subnet
- Database credentials are correct
- VPC endpoints configured

#### 3. EFS mount fails
**Check:**
- EFS mount targets in correct subnets
- Security group allows NFS (port 2049)
- EFS access point configuration
- IAM task role has EFS permissions

#### 4. High costs
**Review:**
- Number of running tasks
- NAT Gateway usage
- Data transfer costs
- CloudWatch Logs retention
- RDS instance type

---

## 📚 Additional Resources

- [AWS ECS Best Practices](https://docs.aws.amazon.com/AmazonECS/latest/bestpracticesguide/)
- [AWS Fargate Documentation](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate.html)
- [CloudFormation User Guide](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/)
- [Docker Best Practices](https://docs.docker.com/develop/dev-best-practices/)

---

## 🤝 Support

For issues or questions:
1. Check the troubleshooting section
2. Review CloudWatch logs
3. Open an issue on GitHub
4. Contact the development team

---

**Last Updated**: December 2026
**Version**: 1.0.0
