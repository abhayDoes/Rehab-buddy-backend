# =====================================================
# RehabBuddy Backend AWS Deployment Script (PowerShell)
# =====================================================

param(
    [string]$Environment = "production",
    [string]$Region = "us-east-1",
    [string]$ImageTag = "latest"
)

$ErrorActionPreference = "Stop"

# Configuration
$AWS_REGION = $Region
$ENVIRONMENT = $Environment
$IMAGE_TAG = $ImageTag

Write-Host "=====================================" -ForegroundColor Green
Write-Host "RehabBuddy Backend Deployment" -ForegroundColor Green
Write-Host "=====================================" -ForegroundColor Green
Write-Host ""
Write-Host "Environment: $ENVIRONMENT"
Write-Host "Region: $AWS_REGION"
Write-Host ""

# Function to print colored messages
function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor Green
}

function Write-Warning {
    param([string]$Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Write-Error {
    param([string]$Message)
    Write-Host "[ERROR] $Message" -ForegroundColor Red
}

# Check prerequisites
function Test-Prerequisites {
    Write-Info "Checking prerequisites..."
    
    if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
        Write-Error "AWS CLI is required but not installed. Aborting."
        exit 1
    }
    
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Write-Error "Docker is required but not installed. Aborting."
        exit 1
    }
    
    Write-Info "Prerequisites check passed."
}

# Get AWS Account ID
function Get-AWSAccountId {
    $accountId = aws sts get-caller-identity --query Account --output text
    return $accountId
}

# Create ECR repository
function New-ECRRepository {
    param([string]$AccountId)
    
    Write-Info "Creating ECR repository if it doesn't exist..."
    
    $repoExists = aws ecr describe-repositories --repository-names rehabbuddy-backend --region $AWS_REGION 2>$null
    
    if (-not $repoExists) {
        aws ecr create-repository `
            --repository-name rehabbuddy-backend `
            --region $AWS_REGION `
            --image-scanning-configuration scanOnPush=true `
            --encryption-configuration encryptionType=AES256
    }
    
    Write-Info "ECR repository ready."
}

# Build Docker image
function Build-DockerImage {
    param([string]$ECRRepository)
    
    Write-Info "Building Docker image..."
    
    Set-Location ..
    docker build -t rehabbuddy-backend:$IMAGE_TAG -f Dockerfile .
    docker tag rehabbuddy-backend:$IMAGE_TAG "${ECRRepository}:${IMAGE_TAG}"
    
    Write-Info "Docker image built successfully."
}

# Push image to ECR
function Push-ImageToECR {
    param(
        [string]$AccountId,
        [string]$ECRRepository
    )
    
    Write-Info "Authenticating with ECR..."
    
    $password = aws ecr get-login-password --region $AWS_REGION
    $password | docker login --username AWS --password-stdin "$AccountId.dkr.ecr.$AWS_REGION.amazonaws.com"
    
    Write-Info "Pushing image to ECR..."
    docker push "${ECRRepository}:${IMAGE_TAG}"
    
    Write-Info "Image pushed successfully."
}

# Deploy CloudFormation stack
function Deploy-Infrastructure {
    param([string]$ECRRepository)
    
    Write-Info "Deploying infrastructure with CloudFormation..."
    
    $stackName = "$ENVIRONMENT-rehabbuddy-stack"
    
    # Check if environment variables are set
    if (-not $env:FIREBASE_PROJECT_ID) {
        Write-Error "FIREBASE_PROJECT_ID environment variable is required"
        exit 1
    }
    
    if (-not $env:GEMINI_API_KEY) {
        Write-Error "GEMINI_API_KEY environment variable is required"
        exit 1
    }
    
    if (-not $env:SECRET_KEY) {
        Write-Error "SECRET_KEY environment variable is required"
        exit 1
    }
    
    # Check if stack exists
    $stackExists = aws cloudformation describe-stacks --stack-name $stackName --region $AWS_REGION 2>$null
    
    if ($stackExists) {
        Write-Info "Stack exists. Updating..."
        aws cloudformation update-stack `
            --stack-name $stackName `
            --template-body file://cloudformation-template.yaml `
            --parameters `
                "ParameterKey=Environment,ParameterValue=$ENVIRONMENT" `
                "ParameterKey=ContainerImage,ParameterValue=${ECRRepository}:${IMAGE_TAG}" `
                "ParameterKey=FirebaseProjectId,ParameterValue=$env:FIREBASE_PROJECT_ID" `
                "ParameterKey=GeminiApiKey,ParameterValue=$env:GEMINI_API_KEY" `
                "ParameterKey=SecretKey,ParameterValue=$env:SECRET_KEY" `
            --capabilities CAPABILITY_IAM `
            --region $AWS_REGION
        
        Write-Info "Waiting for stack update to complete..."
        aws cloudformation wait stack-update-complete --stack-name $stackName --region $AWS_REGION
    } else {
        Write-Info "Stack doesn't exist. Creating..."
        aws cloudformation create-stack `
            --stack-name $stackName `
            --template-body file://cloudformation-template.yaml `
            --parameters `
                "ParameterKey=Environment,ParameterValue=$ENVIRONMENT" `
                "ParameterKey=ContainerImage,ParameterValue=${ECRRepository}:${IMAGE_TAG}" `
                "ParameterKey=FirebaseProjectId,ParameterValue=$env:FIREBASE_PROJECT_ID" `
                "ParameterKey=GeminiApiKey,ParameterValue=$env:GEMINI_API_KEY" `
                "ParameterKey=SecretKey,ParameterValue=$env:SECRET_KEY" `
            --capabilities CAPABILITY_IAM `
            --region $AWS_REGION
        
        Write-Info "Waiting for stack creation to complete..."
        aws cloudformation wait stack-create-complete --stack-name $stackName --region $AWS_REGION
    }
    
    Write-Info "Infrastructure deployed successfully."
}

# Update ECS service
function Update-ECSService {
    Write-Info "Updating ECS service..."
    
    $clusterName = "$ENVIRONMENT-rehabbuddy-cluster"
    $serviceName = "$ENVIRONMENT-rehabbuddy-service"
    
    aws ecs update-service `
        --cluster $clusterName `
        --service $serviceName `
        --force-new-deployment `
        --region $AWS_REGION
    
    Write-Info "Waiting for service to stabilize..."
    aws ecs wait services-stable `
        --cluster $clusterName `
        --services $serviceName `
        --region $AWS_REGION
    
    Write-Info "ECS service updated successfully."
}

# Get deployment URL
function Get-DeploymentURL {
    Write-Info "Retrieving deployment URL..."
    
    $stackName = "$ENVIRONMENT-rehabbuddy-stack"
    $albUrl = aws cloudformation describe-stacks `
        --stack-name $stackName `
        --query 'Stacks[0].Outputs[?OutputKey==`LoadBalancerURL`].OutputValue' `
        --output text `
        --region $AWS_REGION
    
    Write-Host ""
    Write-Host "=====================================" -ForegroundColor Green
    Write-Host "Deployment Complete!" -ForegroundColor Green
    Write-Host "=====================================" -ForegroundColor Green
    Write-Host ""
    Write-Host "Application URL: http://$albUrl"
    Write-Host "API Docs: http://$albUrl/docs"
    Write-Host "Health Check: http://$albUrl/health"
    Write-Host ""
}

# Main deployment flow
function Start-Deployment {
    Test-Prerequisites
    
    $accountId = Get-AWSAccountId
    $ecrRepository = "$accountId.dkr.ecr.$AWS_REGION.amazonaws.com/rehabbuddy-backend"
    
    Write-Host "Account ID: $accountId" -ForegroundColor Cyan
    
    New-ECRRepository -AccountId $accountId
    Build-DockerImage -ECRRepository $ecrRepository
    Push-ImageToECR -AccountId $accountId -ECRRepository $ecrRepository
    
    Set-Location aws
    Deploy-Infrastructure -ECRRepository $ecrRepository
    Update-ECSService
    Get-DeploymentURL
}

# Run deployment
Start-Deployment
