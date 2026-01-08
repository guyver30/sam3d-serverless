"""
RunPod Serverless Handler for SAM3D API

This handler provides serverless endpoints for:
- Image segmentation using Meta's SAM 2
- 3D object generation using Sam-3d-objects pipeline

Usage (local testing):
    python runpod_handler.py --rp_serve_api

Operations:
    - health: Health check
    - segment: Single-point segmentation
    - segment-binary: Multi-point segmentation with mask accumulation
    - generate-3d: 3D Gaussian splat generation
"""

import os
import sys

# ============================================================================
# CRITICAL: Set environment variables BEFORE importing torch/spconv
# ============================================================================
os.environ["CUDA_HOME"] = os.environ.get("CUDA_HOME", "/usr/local/cuda")
os.environ["LIDRA_SKIP_INIT"] = "true"
os.environ["SPCONV_TUNE_DEVICE"] = "0"
os.environ["SPCONV_ALGO_TIME_LIMIT"] = "100"
os.environ["TORCH_CUDA_ARCH_LIST"] = "all"

# Thread limits
os.environ["OMP_NUM_THREADS"] = "4"
os.environ["OPENBLAS_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"
os.environ["VECLIB_MAXIMUM_THREADS"] = "4"
os.environ["NUMEXPR_NUM_THREADS"] = "4"

import io
import base64
import tempfile
import subprocess
import json
from typing import Dict, List, Optional

import numpy as np
import torch

# Set PyTorch defaults before other imports
torch.set_default_dtype(torch.float32)
torch.set_num_threads(4)
torch.set_num_interop_threads(2)

import cv2
from PIL import Image

# RunPod SDK
import runpod

# SAM 2 imports
from transformers import Sam2Processor, Sam2Model

# ============================================================================
# Device Configuration
# ============================================================================
os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"

if torch.cuda.is_available():
    device = torch.device("cuda")
    torch.autocast("cuda", dtype=torch.bfloat16).__enter__()
    if torch.cuda.get_device_properties(0).major >= 8:
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
elif torch.backends.mps.is_available():
    device = torch.device("mps")
else:
    device = torch.device("cpu")

print(f"[RunPod Handler] Using device: {device}")

# ============================================================================
# Global Model State (Lazy Loading)
# ============================================================================
sam_model = None
sam_processor = None

# RunPod volume path for persistent storage
RUNPOD_VOLUME_PATH = os.environ.get("RUNPOD_VOLUME_PATH", "/runpod-volume")


def load_sam_model():
    """Load SAM 2 model (lazy initialization)"""
    global sam_model, sam_processor

    if sam_model is None:
        model_id = "facebook/sam2.1-hiera-large"
        print(f"[RunPod Handler] Loading SAM 2 model from {model_id}...")

        sam_processor = Sam2Processor.from_pretrained(model_id)
        sam_model = Sam2Model.from_pretrained(model_id).to(device)

        print(f"[RunPod Handler] SAM 2 model loaded successfully")

    return sam_model, sam_processor


# ============================================================================
# Operation Handlers
# ============================================================================

def op_health(job_input: Dict) -> Dict:
    """Health check operation"""
    return {
        "status": "healthy",
        "device": str(device),
        "sam_model_loaded": sam_model is not None,
        "model": "facebook/sam2.1-hiera-large",
        "cuda_available": torch.cuda.is_available(),
        "runpod_volume": RUNPOD_VOLUME_PATH,
    }


def op_segment(job_input: Dict) -> Dict:
    """
    Single-point segmentation operation.

    Input:
        - image: base64 encoded image
        - x: X coordinate
        - y: Y coordinate
        - multimask_output: bool (default True)
        - mask_threshold: float (default 0.0)
        - invert_mask: bool (default False)

    Output:
        - success: bool
        - masks: list of {mask: base64, mask_shape: [H, W], score: float}
        - input_point: [x, y]
        - image_shape: [H, W]
    """
    model, processor = load_sam_model()

    # Decode image
    try:
        image_data = base64.b64decode(job_input["image"])
    except Exception as e:
        return {"error": f"Invalid base64 image: {str(e)}"}

    image_pil = Image.open(io.BytesIO(image_data)).convert("RGB")

    x = job_input.get("x", 0)
    y = job_input.get("y", 0)
    multimask_output = job_input.get("multimask_output", True)
    mask_threshold = job_input.get("mask_threshold", 0.0)
    invert_mask = job_input.get("invert_mask", False)

    # Format: [[[[x, y]]]]
    input_points = [[[[x, y]]]]
    input_labels = [[[1]]]

    # Process inputs
    inputs = processor(
        images=image_pil,
        input_points=input_points,
        input_labels=input_labels,
        return_tensors="pt",
    ).to(device)

    # Run inference
    with torch.no_grad():
        outputs = model(**inputs)

    # Post-process masks
    masks = processor.post_process_masks(
        outputs.pred_masks.cpu(), inputs["original_sizes"]
    )[0]

    scores = (
        outputs.iou_preds[0].cpu().numpy().tolist()
        if hasattr(outputs, "iou_preds")
        else [0.95] * masks.shape[0]
    )

    mask_list = []
    for i in range(masks.shape[0]):
        mask = masks[i].numpy()
        mask = np.squeeze(mask)
        if mask.ndim != 2:
            mask = mask[0] if mask.ndim > 2 else mask

        # Threshold
        mask = (mask > mask_threshold).astype(np.uint8) * 255

        # Morphological smoothing
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.GaussianBlur(mask, (5, 5), 0)
        mask = (mask > 127).astype(np.uint8) * 255

        if invert_mask:
            mask = 255 - mask

        # Encode as base64
        mask_image = Image.fromarray(mask, mode="L")
        buffer = io.BytesIO()
        mask_image.save(buffer, format="PNG")
        buffer.seek(0)
        mask_base64 = base64.b64encode(buffer.getvalue()).decode("utf-8")

        mask_list.append({
            "mask": mask_base64,
            "mask_shape": list(mask.shape),
            "score": float(scores[i]) if i < len(scores) else 0.95,
        })

    return {
        "success": True,
        "masks": mask_list,
        "input_point": [x, y],
        "image_shape": [image_pil.height, image_pil.width],
    }


def op_segment_binary(job_input: Dict) -> Dict:
    """
    Multi-point segmentation with mask accumulation.

    Input:
        - image: base64 encoded image
        - points: list of {"x": float, "y": float}
        - previous_mask: base64 PNG (optional)
        - mask_threshold: float (default 0.0)

    Output:
        - success: bool
        - mask: base64 encoded masked image
        - score: float
    """
    model, processor = load_sam_model()

    # Decode image
    try:
        image_data = base64.b64decode(job_input["image"])
    except Exception as e:
        return {"error": f"Invalid base64 image: {str(e)}"}

    points = job_input.get("points", [])
    if not points:
        return {"error": "At least one point required"}

    previous_mask = job_input.get("previous_mask")
    mask_threshold = job_input.get("mask_threshold", 0.0)

    image_pil = Image.open(io.BytesIO(image_data)).convert("RGB")
    image_np = np.array(image_pil)

    # Process each point separately
    all_masks = []
    best_score = 0.0

    for point in points:
        input_points = [[[[point["x"], point["y"]]]]]
        input_labels = [[[1]]]

        inputs = processor(
            images=image_pil,
            input_points=input_points,
            input_labels=input_labels,
            return_tensors="pt",
        ).to(device)

        with torch.no_grad():
            outputs = model(**inputs)

        masks = processor.post_process_masks(
            outputs.pred_masks.cpu(), inputs["original_sizes"]
        )[0]

        scores = (
            outputs.iou_preds[0].cpu().numpy()
            if hasattr(outputs, "iou_preds")
            else np.array([0.95] * masks.shape[0])
        )

        best_idx = np.argmax(scores)
        point_mask = masks[best_idx].numpy()
        point_mask = np.squeeze(point_mask)
        if point_mask.ndim != 2:
            point_mask = point_mask[0] if point_mask.ndim > 2 else point_mask

        point_mask = (point_mask > mask_threshold).astype(np.uint8) * 255
        all_masks.append(point_mask)
        best_score = max(best_score, float(scores[best_idx]))

    # Union all masks
    mask = all_masks[0].copy()
    for i in range(1, len(all_masks)):
        mask = np.maximum(mask, all_masks[i])

    # Add previous mask
    if previous_mask:
        try:
            mask_data = base64.b64decode(previous_mask)
            prev_mask_pil = Image.open(io.BytesIO(mask_data)).convert("L")
            prev_mask_np = np.array(prev_mask_pil)
            mask = np.maximum(mask, prev_mask_np)
        except Exception:
            pass

    # Morphological smoothing
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)
    mask = cv2.GaussianBlur(mask, (3, 3), 0)
    mask = (mask > 127).astype(np.uint8) * 255

    # Check for inverted mask
    if mask.mean() > 127:
        mask = 255 - mask

    # Resize if needed
    if image_np.shape[:2] != mask.shape:
        mask = cv2.resize(
            mask,
            (image_np.shape[1], image_np.shape[0]),
            interpolation=cv2.INTER_NEAREST,
        )

    # Apply mask to image
    mask_normalized = mask.astype(np.float32) / 255.0
    mask_3ch = np.stack([mask_normalized] * 3, axis=-1)
    masked_image = (image_np.astype(np.float32) * mask_3ch).astype(np.uint8)

    # Encode result
    masked_image_pil = Image.fromarray(masked_image, mode="RGB")
    buffer = io.BytesIO()
    masked_image_pil.save(buffer, format="PNG")
    buffer.seek(0)
    mask_base64 = base64.b64encode(buffer.getvalue()).decode("utf-8")

    return {
        "success": True,
        "mask": mask_base64,
        "score": best_score,
    }


def op_generate_3d(job_input: Dict) -> Dict:
    """
    3D Gaussian splat generation using subprocess.

    Input:
        - image: base64 encoded image
        - mask: base64 encoded binary mask
        - seed: int (default 42)

    Output:
        - success: bool
        - ply_path: path to PLY file on volume
        - glb_path: path to GLB file on volume (if generated)
        - gif_path: path to GIF file on volume (if generated)
        - inference_time: float (seconds)
    """
    image_temp_path = None
    mask_temp_path = None

    try:
        # Decode inputs to temp files
        image_bytes = base64.b64decode(job_input["image"])
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            image_temp_path = tmp.name
            tmp.write(image_bytes)

        mask_bytes = base64.b64decode(job_input["mask"])
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            mask_temp_path = tmp.name
            tmp.write(mask_bytes)

        seed = job_input.get("seed", 42)

        # Create output directory on volume
        os.makedirs(RUNPOD_VOLUME_PATH, exist_ok=True)

        # Create temp PLY path
        with tempfile.NamedTemporaryFile(suffix=".ply", delete=False) as tmp:
            ply_temp_path = tmp.name

        # Get subprocess script path
        script_dir = os.path.dirname(os.path.abspath(__file__))
        subprocess_script = os.path.join(script_dir, "generate_3d_subprocess.py")

        print(f"[RunPod Handler] Running 3D generation subprocess...")

        # Set RunPod mode environment variable
        env = os.environ.copy()
        env["RUNPOD_MODE"] = "1"
        env["RUNPOD_VOLUME_PATH"] = RUNPOD_VOLUME_PATH

        # Run subprocess
        result = subprocess.run(
            [
                sys.executable,
                subprocess_script,
                image_temp_path,
                mask_temp_path,
                str(seed),
                ply_temp_path,
                RUNPOD_VOLUME_PATH,
            ],
            capture_output=True,
            text=True,
            timeout=600,  # 10 minute timeout
            env=env,
        )

        # Log output
        if result.stdout:
            print(f"[Subprocess stdout]:\n{result.stdout}")
        if result.stderr:
            print(f"[Subprocess stderr]:\n{result.stderr}")

        if result.returncode != 0:
            error_msg = result.stderr if result.stderr else result.stdout
            return {"error": f"3D generation failed: {error_msg}"}

        # Parse JSON output from subprocess (RunPod mode)
        response = {"success": True}

        # Try to parse JSON output first
        if "RUNPOD_JSON_START" in result.stdout and "RUNPOD_JSON_END" in result.stdout:
            try:
                start_idx = result.stdout.find("RUNPOD_JSON_START") + len("RUNPOD_JSON_START")
                end_idx = result.stdout.find("RUNPOD_JSON_END")
                json_str = result.stdout[start_idx:end_idx].strip()
                subprocess_result = json.loads(json_str)
                response.update(subprocess_result)
            except Exception as e:
                print(f"[RunPod Handler] Warning: Could not parse JSON output: {e}")

        # Fallback to marker parsing
        if "ply_path" not in response:
            if "PLY_URL_START" in result.stdout and "PLY_URL_END" in result.stdout:
                start_idx = result.stdout.find("PLY_URL_START") + len("PLY_URL_START")
                end_idx = result.stdout.find("PLY_URL_END")
                ply_url = result.stdout[start_idx:end_idx].strip()
                # Convert URL to volume path
                if ply_url.startswith("/assets/"):
                    response["ply_path"] = os.path.join(RUNPOD_VOLUME_PATH, ply_url.replace("/assets/", ""))

        if "glb_path" not in response:
            if "MESH_URL_START" in result.stdout and "MESH_URL_END" in result.stdout:
                start_idx = result.stdout.find("MESH_URL_START") + len("MESH_URL_START")
                end_idx = result.stdout.find("MESH_URL_END")
                mesh_url = result.stdout[start_idx:end_idx].strip()
                if mesh_url.startswith("/assets/"):
                    response["glb_path"] = os.path.join(RUNPOD_VOLUME_PATH, mesh_url.replace("/assets/", ""))

        # Read and encode files as base64 for mobile consumption
        # GIF file
        gif_path = response.get("gif_path")
        if gif_path and os.path.exists(gif_path):
            try:
                with open(gif_path, "rb") as f:
                    response["gif_b64"] = base64.b64encode(f.read()).decode("utf-8")
                print(f"[RunPod Handler] Encoded GIF: {len(response['gif_b64'])} chars")
            except Exception as e:
                print(f"[RunPod Handler] Warning: Could not encode GIF: {e}")

        # PLY file
        ply_path = response.get("ply_path")
        if ply_path and os.path.exists(ply_path):
            try:
                with open(ply_path, "rb") as f:
                    response["ply_b64"] = base64.b64encode(f.read()).decode("utf-8")
                print(f"[RunPod Handler] Encoded PLY: {len(response['ply_b64'])} chars")
            except Exception as e:
                print(f"[RunPod Handler] Warning: Could not encode PLY: {e}")

        # GLB file (optional, for completeness)
        glb_path = response.get("glb_path")
        if glb_path and os.path.exists(glb_path):
            try:
                with open(glb_path, "rb") as f:
                    response["glb_b64"] = base64.b64encode(f.read()).decode("utf-8")
                print(f"[RunPod Handler] Encoded GLB: {len(response['glb_b64'])} chars")
            except Exception as e:
                print(f"[RunPod Handler] Warning: Could not encode GLB: {e}")

        return response

    except subprocess.TimeoutExpired:
        return {"error": "3D generation timed out (exceeded 10 minutes)"}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"error": str(e)}
    finally:
        # Cleanup temp files
        for path in [image_temp_path, mask_temp_path]:
            if path and os.path.exists(path):
                try:
                    os.unlink(path)
                except:
                    pass


# ============================================================================
# Main Handler
# ============================================================================

def handler(job: Dict) -> Dict:
    """
    Main RunPod handler with operation routing.

    Expected input format:
    {
        "input": {
            "operation": "health" | "segment" | "segment-binary" | "generate-3d",
            ...operation-specific params
        }
    }
    """
    job_input = job.get("input", {})
    operation = job_input.get("operation", "health")

    print(f"[RunPod Handler] Received operation: {operation}")

    try:
        if operation == "health":
            return op_health(job_input)
        elif operation == "segment":
            return op_segment(job_input)
        elif operation == "segment-binary":
            return op_segment_binary(job_input)
        elif operation == "generate-3d":
            return op_generate_3d(job_input)
        else:
            return {"error": f"Unknown operation: {operation}"}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"error": str(e)}


# ============================================================================
# Entry Point
# ============================================================================

if __name__ == "__main__":
    print("[RunPod Handler] Starting serverless handler...")
    runpod.serverless.start({"handler": handler})
