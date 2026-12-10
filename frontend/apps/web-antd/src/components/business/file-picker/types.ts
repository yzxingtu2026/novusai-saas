import type {
  AttachmentListParams,
  StorageVisibility,
} from '#/types/attachment';

export interface FilePickerProps {
  accept?: string;
  endpoint?: 'admin' | 'tenant';
  imageOnly?: boolean;
  maxConcurrency?: number;
  maxCount?: number;
  maxFileSize?: number;
  maxRetries?: number;
  multiple?: boolean;
  uploadVisibilityOptions?: boolean;
  visibility?: StorageVisibility;
}

export interface UploadTask {
  uid: string;
  file: File;
  name: string;
  size: number;
  readonly visibility: StorageVisibility;
  status: 'cancelled' | 'error' | 'pending' | 'success' | 'uploading';
  percent: number;
  error?: string;
  retryCount: number;
  abortController?: AbortController;
}

export interface UploadRules {
  allowedExtensions: string;
  deniedExtensions: string;
  maxFileSizeMb: number;
  supportedVisibilities: StorageVisibility[];
}

export type AttachmentListQueryParams = AttachmentListParams;
