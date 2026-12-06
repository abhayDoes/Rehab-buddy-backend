#!/bin/bash

# =====================================================
# RehabBuddy Backend AWS Deployment Script
# =====================================================

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Configuration
AWS_REGION="${AWS_REGION:-us-east-1}"
ENVIRONMENT="${ENVIRONMENT:-production}"
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
ECR_REPOSITORY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/rehabbuddy-backend"
IMAGE_TAG="${IMAGE_TAG:-latest}"

echo -e "${GREEN}=====================================${NC}"
echo -e "${GREEN}RehabBuddy Backend Deployment${NC}"
echo -e "${GREEN}=====================================${NC}"
echo ""
echo "Environment: ${ENVIRONMENT}"
echo "Region: ${AWS_REGION}"
echo "Account: ${AWS_ACCOUNT_ID}"
echo ""

# Function to print colored messages
print_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check prerequisites
check_prerequisites() {
    print_info "Checking prerequisites..."
    
    command -v aws >/dev/null 2>&1 || { print_error "AWS CLI is required but not installed. Aborting."; exit 1; }
    command -v docker >/dev/null 2>&1 || { print_error "Docker is required but not installed. Aborting."; exit 1; }
    
    print_info "Prerequisites check passed."
}

# Create ECR repository if it doesn't exist
create_ecr_repository() {
    print_info "Creating ECR repository if it doesn't exist..."
    
    aws ecr describe-repositories --repository-names rehabbuddy-backend --region ${AWS_REGION} 2>/dev/null || \
    aws ecr create-repository \
        --repository-name rehabbuddy-backend \
        --region ${AWS_REGION} \
        --image-scanning-configuration scanOnPush=true \
        --encryption-configuration encryptionType=AES256
    
    print_info "ECR repository ready."
}

# Build Docker image
build_image() {
    print_info "Building Docker image..."
    
    cd ..
    docker build -t rehabbuddy-backend:${IMAGE_TAG} -f Dockerfile .
    docker tag rehabbuddy-backend:${IMAGE_TAG} ${ECR_REPOSITORY}:${IMAGE_TAG}
    
    print_info "Docker image built successfully."
}

# Push image to ECR
push_image() {
    print_info "Authenticating with ECR..."
    
    aws ecr get-login-password --region ${AWS_REGION} | \
        docker login --username AWS --password-stdin ${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com
    
    print_info "Pushing image to ECR..."
    docker push ${ECR_REPOSITORY}:${IMAGE_TAG}
    
    print_info "Image pushed successfully."
}

# Deploy CloudFormation stack
deploy_infrastructure() {
    print_info "Deploying infrastructure with CloudFormation..."
    
    STACK_NAME="${ENVIRONMENT}-rehabbuddy-stack"
    
    # Check if stack exists
    if aws cloudformation describe-stacks --stack-name ${STACK_NAME} --region ${AWS_REGION} >/dev/null 2>&1; then
        print_info "Stack exists. Updating..."
        aws cloudformation update-stack \
            --stack-name ${STACK_NAME} \
            --template-body file://cloudformation-template.yaml \
            --parameters \
                ParameterKey=Environment,ParameterValue=${ENVIRONMENT} \
                ParameterKey=ContainerImage,ParameterValue=${ECR_REPOSITORY}:${IMAGE_TAG} \
                ParameterKey=FirebaseProjectId,ParameterValue=${FIREBASE_PROJECT_ID} \
                ParameterKey=GeminiApiKey,ParameterValue=${GEMINI_API_KEY} \
                ParameterKey=SecretKey,ParameterValue=${SECRET_KEY} \
            --capabilities CAPABILITY_IAM \
            --region ${AWS_REGION}
        
        print_info "Waiting for stack update to complete..."
        aws cloudformation wait stack-update-complete --stack-name ${STACK_NAME} --region ${AWS_REGION}
    else
        print_info "Stack doesn't exist. Creating..."
        aws cloudformation create-stack \
            --stack-name ${STACK_NAME} \
            --template-body file://cloudformation-template.yaml \
            --parameters \
                ParameterKey=Environment,ParameterValue=${ENVIRONMENT} \
                ParameterKey=ContainerImage,ParameterValue=${ECR_REPOSITORY}:${IMAGE_TAG} \
                ParameterKey=FirebaseProjectId,ParameterValue=${FIREBASE_PROJECT_ID} \
                ParameterKey=GeminiApiKey,ParameterValue=${GEMINI_API_KEY} \
                ParameterKey=SecretKey,ParameterValue=${SECRET_KEY} \
            --capabilities CAPABILITY_IAM \
            --region ${AWS_REGION}
        
        print_info "Waiting for stack creation to complete..."
        aws cloudformation wait stack-create-complete --stack-name ${STACK_NAME} --region ${AWS_REGION}
    fi
    
    print_info "Infrastructure deployed successfully."
}

# Update ECS service with new task definition
update_ecs_service() {
    print_info "Updating ECS service..."
    
    CLUSTER_NAME="${ENVIRONMENT}-rehabbuddy-cluster"
    SERVICE_NAME="${ENVIRONMENT}-rehabbuddy-service"
    
    # Force new deployment
    aws ecs update-service \
        --cluster ${CLUSTER_NAME} \
        --service ${SERVICE_NAME} \
        --force-new-deployment \
        --region ${AWS_REGION}
    
    print_info "Waiting for service to stabilize..."
    aws ecs wait services-stable \
        --cluster ${CLUSTER_NAME} \
        --services ${SERVICE_NAME} \
        --region ${AWS_REGION}
    
    print_info "ECS service updated successfully."
}

# Get deployment URL
get_deployment_url() {
    print_info "Retrieving deployment URL..."
    
    STACK_NAME="${ENVIRONMENT}-rehabbuddy-stack"
    ALB_URL=$(aws cloudformation describe-stacks \
        --stack-name ${STACK_NAME} \
        --query 'Stacks[0].Outputs[?OutputKey==`LoadBalancerURL`].OutputValue' \
        --output text \
        --region ${AWS_REGION})
    
    echo ""
    echo -e "${GREEN}=====================================${NC}"
    echo -e "${GREEN}Deployment Complete!${NC}"
    echo -e "${GREEN}=====================================${NC}"
    echo ""
    echo "Application URL: http://${ALB_URL}"
    echo "API Docs: http://${ALB_URL}/docs"
    echo "Health Check: http://${ALB_URL}/health"
    echo ""
}

# Main deployment flow
main() {
    check_prerequisites
    create_ecr_repository
    build_image
    push_image
    deploy_infrastructure
    update_ecs_service
    get_deployment_url
}

# Run main function
main
