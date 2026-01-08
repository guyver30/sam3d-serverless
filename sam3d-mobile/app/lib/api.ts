/**
 * RunPod Serverless API Client
 *
 * Communicates with SAM3D API deployed on RunPod serverless.
 * Supports segmentation (sync) and 3D generation (async with polling).
 */

import { RUNPOD_CONFIG } from "./config";

// ============================================================================
// Types
// ============================================================================

interface RunPodSyncResponse<T> {
  id: string;
  status: "COMPLETED" | "FAILED";
  output?: T;
  error?: string;
}

interface RunPodAsyncResponse {
  id: string;
  status: "IN_QUEUE" | "IN_PROGRESS" | "COMPLETED" | "FAILED";
}

interface RunPodStatusResponse<T> {
  id: string;
  status: "IN_QUEUE" | "IN_PROGRESS" | "COMPLETED" | "FAILED";
  output?: T;
  error?: string;
}

// ============================================================================
// RunPod API Helpers
// ============================================================================

/**
 * Make a synchronous request to RunPod (for fast operations like segmentation)
 */
async function runpodSync<T>(
  operation: string,
  params: Record<string, any>
): Promise<T> {
  const url = `${RUNPOD_CONFIG.baseUrl}/runsync`;

  console.log(`[RunPod API] Sync request: ${operation}`);

  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${RUNPOD_CONFIG.apiKey}`,
    },
    body: JSON.stringify({
      input: {
        operation,
        ...params,
      },
    }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`RunPod request failed: ${response.status} - ${errorText}`);
  }

  const result: RunPodSyncResponse<T> = await response.json();

  if (result.status === "FAILED") {
    throw new Error(result.error || "RunPod operation failed");
  }

  if (!result.output) {
    throw new Error("RunPod returned empty output");
  }

  return result.output;
}

/**
 * Start an asynchronous job on RunPod (for long operations like 3D generation)
 */
async function runpodAsync(
  operation: string,
  params: Record<string, any>
): Promise<string> {
  const url = `${RUNPOD_CONFIG.baseUrl}/run`;

  console.log(`[RunPod API] Async request: ${operation}`);

  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${RUNPOD_CONFIG.apiKey}`,
    },
    body: JSON.stringify({
      input: {
        operation,
        ...params,
      },
    }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(
      `RunPod async request failed: ${response.status} - ${errorText}`
    );
  }

  const result: RunPodAsyncResponse = await response.json();
  console.log(`[RunPod API] Job started: ${result.id}`);

  return result.id;
}

/**
 * Check status of an async RunPod job
 */
async function runpodStatus<T>(jobId: string): Promise<RunPodStatusResponse<T>> {
  const url = `${RUNPOD_CONFIG.baseUrl}/status/${jobId}`;

  const response = await fetch(url, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${RUNPOD_CONFIG.apiKey}`,
    },
  });

  if (!response.ok) {
    if (response.status === 404) {
      throw new Error("Job not found");
    }
    throw new Error(`Status check failed: ${response.status}`);
  }

  return response.json();
}

// ============================================================================
// SAM2 Segmentation API
// ============================================================================

interface SegmentResponse {
  success: boolean;
  mask: string; // base64 encoded masked image
  score: number;
}

/**
 * Perform multi-point segmentation using SAM2
 */
export async function segmentWithSam2(input: {
  image_b64: string;
  points: Array<{ x: number; y: number }>;
  previous_mask?: string;
  mask_threshold?: number;
}): Promise<SegmentResponse> {
  const params: Record<string, any> = {
    image: input.image_b64,
    points: input.points,
    mask_threshold: input.mask_threshold ?? 0.0,
  };

  if (input.previous_mask) {
    params.previous_mask = input.previous_mask;
  }

  const result = await runpodSync<SegmentResponse>("segment-binary", params);

  return {
    success: result.success,
    mask: result.mask,
    score: result.score,
  };
}

// ============================================================================
// 3D Generation API
// ============================================================================

interface Generate3dOutput {
  success: boolean;
  gif_b64?: string;
  ply_b64?: string;
  glb_b64?: string;
  ply_path?: string;
  glb_path?: string;
  gif_path?: string;
  inference_time?: number;
  error?: string;
}

/**
 * Start 3D generation (returns job ID for polling)
 */
async function startSam3dGeneration(input: {
  image_b64: string;
  mask_b64: string;
  seed?: number;
}): Promise<string> {
  const jobId = await runpodAsync("generate-3d", {
    image: input.image_b64,
    mask: input.mask_b64,
    seed: input.seed ?? 42,
  });

  return jobId;
}

/**
 * Poll for 3D generation results
 */
async function pollSam3dStatus(
  jobId: string,
  maxAttempts: number = RUNPOD_CONFIG.polling.maxAttempts,
  pollInterval: number = RUNPOD_CONFIG.polling.interval,
  onProgress?: (progress: number, status: string) => void
): Promise<Generate3dOutput> {
  let attempts = 0;

  while (attempts < maxAttempts) {
    try {
      const statusData = await runpodStatus<Generate3dOutput>(jobId);

      // Map RunPod status to progress
      let progress = 0;
      let statusText = statusData.status.toLowerCase();

      switch (statusData.status) {
        case "IN_QUEUE":
          progress = 10;
          statusText = "queued";
          break;
        case "IN_PROGRESS":
          progress = 50;
          statusText = "processing";
          break;
        case "COMPLETED":
          progress = 100;
          statusText = "completed";
          break;
        case "FAILED":
          statusText = "failed";
          break;
      }

      console.log(
        `[${attempts + 1}/${maxAttempts}] Status: ${statusData.status}, Progress: ${progress}%`
      );

      if (onProgress) {
        onProgress(progress, statusText);
      }

      if (statusData.status === "COMPLETED") {
        if (!statusData.output) {
          throw new Error("Job completed but no output returned");
        }

        console.log("Job completed, output keys:", Object.keys(statusData.output));
        console.log("Has gif_b64:", !!statusData.output.gif_b64);
        console.log("Has ply_b64:", !!statusData.output.ply_b64);

        return statusData.output;
      }

      if (statusData.status === "FAILED") {
        throw new Error(statusData.error || "3D generation failed");
      }

      // Still in queue or processing, wait and retry
      await new Promise((r) => setTimeout(r, pollInterval));
      attempts++;
    } catch (error: any) {
      console.error(`Poll attempt ${attempts + 1} failed:`, error);
      throw error;
    }
  }

  throw new Error(
    `3D generation timed out after ${(maxAttempts * pollInterval) / 1000} seconds`
  );
}

/**
 * Main function: Start 3D generation and poll for results
 * Returns both GIF (for display) and PLY (for storage)
 */
export async function generateSam3dObject(input: {
  image_b64: string;
  mask_b64: string;
  seed?: number;
  onProgress?: (progress: number, status: string) => void;
}): Promise<{
  success: boolean;
  gif_b64?: string;
  ply_b64?: string;
  glb_b64?: string;
  error?: string;
}> {
  try {
    console.log("Starting 3D generation...");

    // Step 1: Start the async job
    const jobId = await startSam3dGeneration({
      image_b64: input.image_b64,
      mask_b64: input.mask_b64,
      seed: input.seed,
    });
    console.log(`Job started with ID: ${jobId}`);

    // Step 2: Poll for results
    const result = await pollSam3dStatus(
      jobId,
      RUNPOD_CONFIG.polling.maxAttempts,
      RUNPOD_CONFIG.polling.interval,
      input.onProgress
    );

    console.log("3D generation complete!");

    return {
      success: true,
      gif_b64: result.gif_b64,
      ply_b64: result.ply_b64,
      glb_b64: result.glb_b64,
    };
  } catch (error: any) {
    console.error("3D generation error:", error);
    return {
      success: false,
      error: error?.message ?? "Unknown error",
    };
  }
}

// ============================================================================
// Health Check API
// ============================================================================

interface HealthResponse {
  status: string;
  device: string;
  sam_model_loaded: boolean;
  model: string;
  cuda_available: boolean;
}

/**
 * Check API health status
 */
export async function checkHealth(): Promise<HealthResponse> {
  return runpodSync<HealthResponse>("health", {});
}
