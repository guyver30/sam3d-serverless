# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SAM 2 Image Segmentation + 3D Object Generation FastAPI service. Provides HTTP API endpoints that use Meta's Segment Anything Model 2 (SAM 2) for segmentation masks and invokes the sam-3d-objects pipeline to generate 3D Gaussian splats (PLY), animated GIFs, and texture-baked GLB meshes.

Designed to work with the Sam3D Mobile app (https://github.com/andrisgauracs/sam3d-mobile).

## Development Commands

```bash
# Initial setup (must source to stay in conda env)
source setup.sh

# Development with auto-reload
uvicorn api:app --host 0.0.0.0 --port 8000 --reload --log-level debug

# Development without reload
python api.py

# Production with multiple workers
uvicorn api:app --host 0.0.0.0 --port 8000 --workers 4 --log-level info
```

No test or lint commands are configured.

## Architecture

### Main Files

- **api.py**: FastAPI application. Loads SAM 2 model on startup ("facebook/sam2.1-hiera-large"). Provides `/segment`, `/segment-binary`, `/generate-3d`, `/generate-3d-status/{task_id}`, `/assets-list`, and `/health` endpoints. Stores async 3D generation tasks in memory.

- **generate_3d_subprocess.py**: Subprocess wrapper for 3D generation. Spawned by api.py for each `/generate-3d` request to isolate GPU memory and avoid spconv state conflicts. Runs the sam-3d-objects pipeline, generates Gaussian splats, exports PLY/GLB/GIF files.

- **setup.sh**: Environment bootstrap script. Clones sam-3d-objects repo, sets up conda environment "sam3d-objects", installs PyTorch with CUDA 12.1, downloads model checkpoints.

### Key Paths

- `./sam-3d-objects/` - External repository cloned by setup.sh
- `./sam-3d-objects/notebook/` - Core inference module
- `./sam-3d-objects/checkpoints/hf/pipeline.yaml` - Pipeline configuration
- `./assets/` - Output directory for generated PLY/GIF/GLB files (created at runtime)

### Request Flow

```
/segment, /segment-binary → SAM 2 Model (in-process)

/generate-3d → Background task → Subprocess (generate_3d_subprocess.py)
    → Load sam-3d-objects pipeline
    → Process image + mask
    → Run inference → Generate Gaussian Splat
    → Export GLB/PLY/GIF to /assets/
    → Return URLs via stdout markers

/generate-3d-status/{task_id} → Poll for results
```

## Critical Environment Variables

These must be set before importing torch/spconv (handled in both Python files):

```python
CUDA_HOME = CONDA_PREFIX
SPCONV_ALGO_TIME_LIMIT = "100"  # 100ms, prevents infinite tuning
LIDRA_SKIP_INIT = "true"
```

## Key Implementation Details

- Subprocess architecture is intentional - prevents GPU memory leaks and spconv state conflicts
- 10-minute timeout for 3D generation tasks
- Base64 encoding for image/mask transport over HTTP
- Task storage is in-memory (not persistent)
- Supports CUDA (preferred), MPS (macOS fallback), CPU
- TF32 enabled for CUDA compute capability >= 8.0
- Default dtype must be float32 for spconv compatibility
