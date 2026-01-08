# RunPod Serverless Deployment Guide

This guide covers deploying the SAM3D API as a RunPod serverless endpoint.

## Prerequisites

- Docker installed locally
- RunPod account with API key
- HuggingFace account with access to `facebook/sam-3d-objects` model
- (Optional) Docker Hub or other container registry account

## Architecture Overview

```
Client Request → RunPod /runsync or /run
    ↓
runpod_handler.py (operation routing)
    ├── health      → Health check
    ├── segment     → SAM 2 single-point segmentation
    ├── segment-binary → SAM 2 multi-point segmentation
    └── generate-3d → 3D Gaussian splat generation (subprocess)
                          ↓
                      Save to /runpod-volume/
                          ↓
                      Return file paths
```

## Step 1: Build the Docker Image

```bash
# Set your HuggingFace token
export HF_TOKEN=your_huggingface_token_here

# Build for linux/amd64 (required for RunPod)
docker build --platform linux/amd64 \
    --build-arg HF_TOKEN=$HF_TOKEN \
    -t sam3d-runpod:latest \
    -f Dockerfile.runpod .
```

**Note:** The build downloads ~10-20GB of model checkpoints. This takes time but ensures fast cold starts in production.

## Step 2: Test Locally (Optional)

```bash
# Run with GPU support
docker run --gpus all -p 8000:8000 \
    -v $(pwd)/test-volume:/runpod-volume \
    sam3d-runpod:latest

# In another terminal, test health endpoint
curl -X POST http://localhost:8000/runsync \
    -H "Content-Type: application/json" \
    -d '{"input": {"operation": "health"}}'
```

## Step 3: Push to Container Registry

```bash
# Tag for your registry
docker tag sam3d-runpod:latest your-dockerhub-username/sam3d-runpod:latest

# Push
docker push your-dockerhub-username/sam3d-runpod:latest
```

## Step 4: Create RunPod Endpoint

1. Go to [RunPod Serverless Console](https://www.runpod.io/console/serverless)
2. Click **"New Endpoint"**
3. Configure:
   - **Container Image:** `your-dockerhub-username/sam3d-runpod:latest`
   - **GPU Type:** A40 (48GB) or A100 recommended for 3D generation
   - **Max Workers:** Set based on expected load
   - **Idle Timeout:** 60 seconds (or higher to reduce cold starts)
   - **Execution Timeout:** 600 seconds (10 minutes for 3D generation)

4. **Attach Network Volume:**
   - Create a Network Volume in RunPod
   - Mount it at `/runpod-volume`
   - This stores generated PLY/GLB/GIF files

5. Click **"Create Endpoint"**

## Step 5: Test the Endpoint

### Health Check
```bash
curl -X POST https://api.runpod.ai/v2/YOUR_ENDPOINT_ID/runsync \
    -H "Authorization: Bearer YOUR_RUNPOD_API_KEY" \
    -H "Content-Type: application/json" \
    -d '{"input": {"operation": "health"}}'
```

### Segmentation
```bash
# Encode your image as base64
IMAGE_B64=$(base64 -w 0 your_image.jpg)

curl -X POST https://api.runpod.ai/v2/YOUR_ENDPOINT_ID/runsync \
    -H "Authorization: Bearer YOUR_RUNPOD_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{
        \"input\": {
            \"operation\": \"segment\",
            \"image\": \"$IMAGE_B64\",
            \"x\": 200,
            \"y\": 150
        }
    }"
```

### 3D Generation (Async recommended)
```bash
# For long-running 3D generation, use async mode
IMAGE_B64=$(base64 -w 0 your_image.jpg)
MASK_B64=$(base64 -w 0 your_mask.png)

# Submit job
curl -X POST https://api.runpod.ai/v2/YOUR_ENDPOINT_ID/run \
    -H "Authorization: Bearer YOUR_RUNPOD_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{
        \"input\": {
            \"operation\": \"generate-3d\",
            \"image\": \"$IMAGE_B64\",
            \"mask\": \"$MASK_B64\",
            \"seed\": 42
        }
    }"

# Response contains job ID
# {"id": "job-abc123", "status": "IN_QUEUE"}

# Poll for results
curl https://api.runpod.ai/v2/YOUR_ENDPOINT_ID/status/job-abc123 \
    -H "Authorization: Bearer YOUR_RUNPOD_API_KEY"
```

## API Reference

### Operations

#### `health`
Health check endpoint.

**Request:**
```json
{"input": {"operation": "health"}}
```

**Response:**
```json
{
    "status": "healthy",
    "device": "cuda:0",
    "sam_model_loaded": true,
    "model": "facebook/sam2.1-hiera-large"
}
```

#### `segment`
Single-point segmentation returning multiple mask candidates.

**Request:**
```json
{
    "input": {
        "operation": "segment",
        "image": "<base64_image>",
        "x": 200,
        "y": 150,
        "multimask_output": true,
        "mask_threshold": 0.0,
        "invert_mask": false
    }
}
```

**Response:**
```json
{
    "success": true,
    "masks": [
        {"mask": "<base64_png>", "mask_shape": [1024, 768], "score": 0.95},
        {"mask": "<base64_png>", "mask_shape": [1024, 768], "score": 0.88}
    ],
    "input_point": [200, 150],
    "image_shape": [1024, 768]
}
```

#### `segment-binary`
Multi-point segmentation with mask accumulation.

**Request:**
```json
{
    "input": {
        "operation": "segment-binary",
        "image": "<base64_image>",
        "points": [
            {"x": 200, "y": 150},
            {"x": 300, "y": 200}
        ],
        "previous_mask": "<base64_png_optional>",
        "mask_threshold": 0.0
    }
}
```

**Response:**
```json
{
    "success": true,
    "mask": "<base64_masked_image>",
    "score": 0.92
}
```

#### `generate-3d`
3D Gaussian splat generation from image and mask.

**Request:**
```json
{
    "input": {
        "operation": "generate-3d",
        "image": "<base64_image>",
        "mask": "<base64_mask>",
        "seed": 42
    }
}
```

**Response:**
```json
{
    "success": true,
    "ply_path": "/runpod-volume/ply_abc123.ply",
    "glb_path": "/runpod-volume/mesh_abc123.glb",
    "gif_path": "/runpod-volume/ply_abc123.gif",
    "inference_time": 45.2,
    "gpu_memory_peak_gb": 8.5
}
```

## Python Client Example

```python
import runpod
import base64

# Initialize client
runpod.api_key = "YOUR_RUNPOD_API_KEY"
endpoint = runpod.Endpoint("YOUR_ENDPOINT_ID")

# Health check
result = endpoint.run_sync({"operation": "health"})
print(result)

# Segmentation
with open("image.jpg", "rb") as f:
    image_b64 = base64.b64encode(f.read()).decode()

result = endpoint.run_sync({
    "operation": "segment",
    "image": image_b64,
    "x": 200,
    "y": 150
})
print(f"Found {len(result['masks'])} masks")

# 3D Generation (async)
with open("mask.png", "rb") as f:
    mask_b64 = base64.b64encode(f.read()).decode()

job = endpoint.run({
    "operation": "generate-3d",
    "image": image_b64,
    "mask": mask_b64,
    "seed": 42
})

# Wait for completion
result = job.output()
print(f"PLY saved to: {result['ply_path']}")
```

## Cost Optimization Tips

1. **GPU Selection:**
   - Use A40 (48GB) for 3D generation
   - A10G (24GB) may work for segmentation-only workloads

2. **Scaling:**
   - Set Min Workers = 0 for cost savings (accept cold start delay)
   - Set Min Workers = 1 for faster response (always-on cost)

3. **Cold Start Reduction:**
   - Models are pre-cached in the Docker image
   - Typical cold start: 2-3 minutes
   - Warm invocations: seconds

4. **Network Volume:**
   - Use for persistent storage of generated assets
   - Consider lifecycle policies to clean old files

## Troubleshooting

### Cold start timeout
- Increase execution timeout to 600+ seconds
- Ensure models are properly baked into the Docker image

### Out of GPU memory
- Use A40 or A100 GPU
- Reduce batch size if processing multiple items

### Checkpoint download fails during build
- Verify HF_TOKEN is valid and has model access
- Try `huggingface-cli login` locally first

### spconv errors
- Ensure SPCONV_ALGO_TIME_LIMIT=100 is set
- The subprocess architecture isolates spconv state

## Files Reference

| File | Purpose |
|------|---------|
| `runpod_handler.py` | Main serverless handler |
| `generate_3d_subprocess.py` | 3D generation subprocess (spconv isolation) |
| `Dockerfile.runpod` | Container build configuration |
| `test_input.json` | Local testing payload |
| `.env.runpod.example` | Environment variable template |
