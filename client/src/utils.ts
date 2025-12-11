/**
 * Utility functions
 */

export function generateUUID(): string {
  return crypto.randomUUID();
}

export function formatDuration(seconds: number): string {
  return `${seconds.toFixed(2)}s`;
}

export function formatTimestamp(): string {
  const now = new Date();
  return now.toLocaleTimeString();
}
