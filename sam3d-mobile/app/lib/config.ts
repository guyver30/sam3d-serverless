/**
 * RunPod Serverless Configuration
 *
 * Configure your RunPod endpoint credentials here.
 * For production, consider using Expo SecureStore for the API key.
 */

export const RUNPOD_CONFIG = {
  // RunPod endpoint ID (from your serverless endpoint URL)
  // e.g., if your endpoint is https://api.runpod.ai/v2/abc123xyz/...
  // then endpointId = "abc123xyz"
  endpointId: "YOUR_ENDPOINT_ID",

  // RunPod API key (from https://www.runpod.io/console/user/settings)
  // WARNING: In production, store this securely using Expo SecureStore
  apiKey: "YOUR_API_KEY",

  // Computed base URL
  get baseUrl(): string {
    return `https://api.runpod.ai/v2/${this.endpointId}`;
  },

  // Polling configuration for async operations (3D generation)
  polling: {
    // Interval between status checks (milliseconds)
    interval: 2000,

    // Maximum number of poll attempts before timeout
    // 300 attempts * 2 seconds = 10 minutes max wait
    maxAttempts: 300,
  },

  // Request timeout for sync operations (milliseconds)
  syncTimeout: 60000, // 60 seconds for segmentation
};

/**
 * Validate configuration
 * Call this on app startup to ensure config is set
 */
export function validateConfig(): { valid: boolean; errors: string[] } {
  const errors: string[] = [];

  if (
    !RUNPOD_CONFIG.endpointId ||
    RUNPOD_CONFIG.endpointId === "YOUR_ENDPOINT_ID"
  ) {
    errors.push("RUNPOD_CONFIG.endpointId is not configured");
  }

  if (!RUNPOD_CONFIG.apiKey || RUNPOD_CONFIG.apiKey === "YOUR_API_KEY") {
    errors.push("RUNPOD_CONFIG.apiKey is not configured");
  }

  return {
    valid: errors.length === 0,
    errors,
  };
}
