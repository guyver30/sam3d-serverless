# SAM3D - Image Segmentation & 3D Object Generation

A complete solution for generating 3D Gaussian splat models from images using Meta's SAM 2 for segmentation and Sam-3d-objects for 3D reconstruction.

This repository contains two main components:
- **SAM3D API** - Backend service (FastAPI + RunPod Serverless)
- **SAM3D Mobile** - Expo/React Native mobile app

---

## 1. Project Structure

```
sam3d-api/
│
├── api.py                      # FastAPI server (local development)
├── runpod_handler.py           # RunPod serverless handler
├── generate_3d_subprocess.py   # 3D generation subprocess (GPU isolation)
├── setup.sh                    # Environment setup script
├── requirements.txt            # Python dependencies
├── Dockerfile.runpod           # RunPod container build
├── RUNPOD_DEPLOYMENT.md        # Deployment guide
│
├── sam-3d-objects/             # Meta's 3D pipeline (cloned by setup.sh)
│   ├── notebook/               # Core inference code
│   └── checkpoints/hf/         # Model weights
│
├── assets/                     # Generated output files (runtime)
│
└── sam3d-mobile/               # Mobile application
    ├── app/
    │   ├── index.tsx           # Home screen (image selection)
    │   ├── segment.tsx         # Segmentation screen
    │   ├── viewer.tsx          # 3D model viewer
    │   ├── saved-models.tsx    # Saved models gallery
    │   ├── _layout.tsx         # App routing
    │   └── lib/
    │       ├── api.ts          # RunPod API client
    │       ├── config.ts       # RunPod configuration
    │       ├── image.ts        # Image processing
    │       ├── gifCache.ts     # In-memory cache
    │       ├── gifStorage.ts   # GIF persistence
    │       └── plyStorage.ts   # PLY persistence
    ├── package.json
    └── app.json
```

---

## 2. Features

### API Features

| Feature | Description |
|---------|-------------|
| SAM 2 Segmentation | Multi-point object segmentation using Meta's SAM 2.1 |
| 3D Generation | Generate Gaussian splat 3D models from segmented objects |
| Multiple Outputs | PLY (point cloud), GLB (mesh), GIF (animated preview) |
| Subprocess Isolation | GPU memory isolation for stable 3D generation |
| Dual Deployment | Local FastAPI or RunPod Serverless |

### Mobile App Features

| Feature | Description |
|---------|-------------|
| Camera/Gallery | Capture or select images for processing |
| Multi-Point Selection | Tap multiple points to refine segmentation |
| Real-Time Mask Preview | See segmentation mask overlaid on image |
| 3D Preview | View animated GIF of generated 3D model |
| PLY Export | Share/export PLY files to other apps |
| Local Storage | Save and manage generated models |

---

## 3. Configuration

### API Configuration

#### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `SAM3D_NOTEBOOK_PATH` | Path to sam-3d-objects notebook | `./sam-3d-objects/notebook` |
| `SAM3D_CONFIG_PATH` | Path to pipeline config | `./sam-3d-objects/checkpoints/hf/pipeline.yaml` |
| `SPCONV_ALGO_TIME_LIMIT` | spconv tuning timeout (ms) | `100` |
| `RUNPOD_VOLUME_PATH` | RunPod volume mount | `/runpod-volume` |

#### RunPod Build Arguments

```bash
HF_TOKEN=your_huggingface_token  # Required for model download
```

### Mobile App Configuration

Edit `sam3d-mobile/app/lib/config.ts`:

```typescript
export const RUNPOD_CONFIG = {
  endpointId: "YOUR_ENDPOINT_ID",   // From RunPod console
  apiKey: "YOUR_API_KEY",           // From RunPod settings

  polling: {
    interval: 2000,                 // Poll every 2 seconds
    maxAttempts: 300,               // 10 minute timeout
  },
};
```

**Where to find credentials:**
- **Endpoint ID**: Your RunPod serverless endpoint URL contains it: `https://api.runpod.ai/v2/ENDPOINT_ID/...`
- **API Key**: RunPod Console → Settings → API Keys

---

## 4. Setup & Launch

### Option A: Local Development

#### API Setup

```bash
# 1. Clone repository
git clone https://github.com/andrisgauracs/sam3d-api.git
cd sam3d-api

# 2. Authenticate with HuggingFace
pip install 'huggingface-hub[cli]<1.0'
huggingface-cli login

# 3. Run setup (creates conda env, downloads models)
source setup.sh

# 4. Start API server
uvicorn api:app --host 0.0.0.0 --port 8000 --reload
```

#### Mobile App Setup (Local API)

```bash
cd sam3d-mobile
npm install

# For local API, temporarily modify app/lib/api.ts:
# Change RunPod calls to direct fetch to:
# - iOS Simulator: http://localhost:8000
# - Android Emulator: http://10.0.2.2:8000

npx expo start
```

---

### Option B: RunPod Serverless Deployment

#### Step 1: Build & Push Docker Image

```bash
# Build image
docker build --platform linux/amd64 \
    --build-arg HF_TOKEN=your_huggingface_token \
    -t your-registry/sam3d-runpod:latest \
    -f Dockerfile.runpod .

# Push to registry
docker push your-registry/sam3d-runpod:latest
```

#### Step 2: Create RunPod Endpoint

1. Go to [RunPod Serverless Console](https://www.runpod.io/console/serverless)
2. Click **New Endpoint**
3. Configure:
   - **Container Image**: `your-registry/sam3d-runpod:latest`
   - **GPU**: A40 or A100 (48GB+ recommended)
   - **Timeout**: 600 seconds
4. **Attach Network Volume** at `/runpod-volume`
5. Click **Create**

#### Step 3: Configure Mobile App

Edit `sam3d-mobile/app/lib/config.ts`:

```typescript
export const RUNPOD_CONFIG = {
  endpointId: "abc123xyz",        // Your endpoint ID
  apiKey: "rpa_XXXXXXXXXXXX",     // Your API key
  polling: {
    interval: 2000,
    maxAttempts: 300,
  },
};
```

#### Step 4: Run Mobile App

```bash
cd sam3d-mobile
npm install
npx expo start
```

---

## API Reference

### Local API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/segment` | POST | Single-point segmentation |
| `/segment-binary` | POST | Multi-point segmentation |
| `/generate-3d` | POST | Start 3D generation |
| `/generate-3d-status/{task_id}` | GET | Poll generation status |

### RunPod Serverless Operations

All operations use POST to `/runsync` (sync) or `/run` (async):

```bash
# Health check
curl -X POST https://api.runpod.ai/v2/ENDPOINT_ID/runsync \
  -H "Authorization: Bearer API_KEY" \
  -d '{"input": {"operation": "health"}}'

# Segmentation
curl -X POST https://api.runpod.ai/v2/ENDPOINT_ID/runsync \
  -H "Authorization: Bearer API_KEY" \
  -d '{"input": {"operation": "segment-binary", "image": "base64...", "points": [{"x":200,"y":150}]}}'

# 3D Generation (async)
curl -X POST https://api.runpod.ai/v2/ENDPOINT_ID/run \
  -H "Authorization: Bearer API_KEY" \
  -d '{"input": {"operation": "generate-3d", "image": "base64...", "mask": "base64..."}}'

# Check status
curl https://api.runpod.ai/v2/ENDPOINT_ID/status/JOB_ID \
  -H "Authorization: Bearer API_KEY"
```

---

## Output Files

| Type | Extension | Description |
|------|-----------|-------------|
| PLY | `.ply` | Point cloud with RGB (Gaussian splat) |
| GLB | `.glb` | Textured 3D mesh |
| GIF | `.gif` | Animated 360° preview |

---

## Requirements

### API
- Python 3.10+
- CUDA 12.1+
- 48GB+ GPU VRAM (for 3D generation)

### Mobile App
- Node.js 18+
- Expo CLI
- iOS 13+ / Android 10+

---

## License

MIT
