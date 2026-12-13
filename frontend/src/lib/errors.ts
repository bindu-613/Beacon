import { ApiError } from '../api/client';

export interface ErrorInfo {
  message: string;
  requestId: string | null;
}

/** Message and request ID for any thrown value, so error notes can show both. */
export function toErrorInfo(error: unknown, fallback: string): ErrorInfo {
  if (error instanceof ApiError) return { message: error.message, requestId: error.requestId };
  if (error instanceof Error && error.message) return { message: error.message, requestId: null };
  return { message: fallback, requestId: null };
}
