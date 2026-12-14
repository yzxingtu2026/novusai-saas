/**
 * Tenant attachment management API / 企业端附件管理 API
 * Backend: /tenant/attachments/* / 对接后端 /tenant/attachments/* 接口
 *
 * @module api/tenant/attachment
 */
import type {
  AttachmentInfo,
  AttachmentInfoRaw,
  AttachmentListParams,
  AttachmentUrlResult,
  StorageQuotaInfo,
  StorageQuotaInfoRaw,
  StorageVisibility,
} from '#/types/attachment';
import type { PaginatedResponse, SelectOption } from '#/types/query';
import type { ApiRequestOptions } from '#/utils/request';

import {
  checkedPreflight,
  FILE_PREFLIGHT_TIMEOUT_MS,
} from '#/api/shared/attachment-preflight';
import {
  initDirectUploadApi,
  isDirectUploadUnsupported,
  uploadDirectObject,
} from '#/api/shared/attachment-direct-upload';
import {
  transformAttachmentInfo,
  transformStorageQuota,
} from '#/api/shared/attachment-transform';
import {
  FILE_UPLOAD_FINALIZE_TIMEOUT_MS,
  FILE_UPLOAD_TIMEOUT_MS,
} from '#/constants/upload';
import { downloadBlob } from '#/utils/download';
import { computeFileHash } from '#/utils/file-hash';
import { requestClient } from '#/utils/request';

// ============================================================
// Type definitions / 类型定义
// ============================================================

/** Attachment list response / 附件列表响应 */
export interface AttachmentListResponse {
  items: AttachmentInfo[];
  total: number;
  page: number;
  page_size: number;
}

// ============================================================
// API functions / API 接口
// ============================================================

const API_PREFIX = '/tenant/attachments';

/**
 * Get attachment list / 获取附件列表
 * GET /tenant/attachments
 *
 * Permission: attachment:list / 权限: attachment:list
 */
export async function getAttachmentListApi(
  params?: AttachmentListParams,
  options?: ApiRequestOptions,
): Promise<AttachmentListResponse> {
  const response = await requestClient.get<
    PaginatedResponse<AttachmentInfoRaw>
  >(API_PREFIX, { params, ...options });

  return {
    items: response.items.map((item) => transformAttachmentInfo(item)),
    total: response.total,
    page: response.page,
    page_size: response.page_size,
  };
}

/**
 * Get attachment detail / 获取附件详情
 * GET /tenant/attachments/{attachment_id}
 *
 * Permission: attachment:detail / 权限: attachment:detail
 */
export async function getAttachmentDetailApi(
  attachmentId: number,
  options?: ApiRequestOptions,
): Promise<AttachmentInfo> {
  const raw = await requestClient.get<AttachmentInfoRaw>(
    `${API_PREFIX}/${attachmentId}`,
    options,
  );
  return transformAttachmentInfo(raw);
}

/**
 * Delete attachment / 删除附件
 * DELETE /tenant/attachments/{attachment_id}
 *
 * Permission: attachment:delete / 权限: attachment:delete
 */
export async function deleteAttachmentApi(
  attachmentId: number,
  options?: ApiRequestOptions,
): Promise<void> {
  await requestClient.delete(`${API_PREFIX}/${attachmentId}`, options);
}

/**
 * Get attachment select options / 获取附件下拉选项
 * GET /tenant/attachments/select
 */
export async function getAttachmentSelectApi(
  params?: Record<string, unknown>,
  options?: ApiRequestOptions,
): Promise<SelectOption[]> {
  const response = await requestClient.get<{ items: SelectOption[] }>(
    `${API_PREFIX}/select`,
    { params, ...options },
  );
  return response.items;
}

/**
 * Get storage quota / 获取存储配额
 * GET /tenant/attachments/storage-quota
 *
 * Permission: attachment:storage_quota / 权限: attachment:storage_quota
 */
export async function getStorageQuotaApi(
  options?: ApiRequestOptions,
): Promise<StorageQuotaInfo> {
  const raw = await requestClient.get<StorageQuotaInfoRaw>(
    `${API_PREFIX}/storage-quota`,
    options,
  );
  return transformStorageQuota(raw);
}

/**
 * Download attachment blob / 下载附件二进制
 * GET /tenant/attachments/{attachment_id}/download
 */
export async function downloadAttachmentApi(
  attachmentId: number,
  filename: string,
  mimeType?: null | string,
  options?: ApiRequestOptions,
): Promise<void> {
  const blob = await requestClient.download<Blob>(
    `${API_PREFIX}/${attachmentId}/download`,
    options,
  );
  downloadBlob(blob, {
    filename,
    ...(mimeType ? { mimeType } : {}),
  });
}

/**
 * Get preview URL / 获取预览链接
 * GET /tenant/attachments/{attachment_id}/preview-url
 *
 * Permission: attachment:preview_url / 权限: attachment:preview_url
 */
export async function getAttachmentPreviewUrlApi(
  attachmentId: number,
  params?: { expires?: number },
  options?: ApiRequestOptions,
): Promise<AttachmentUrlResult> {
  return requestClient.get<AttachmentUrlResult>(
    `${API_PREFIX}/${attachmentId}/preview-url`,
    { params, ...options },
  );
}

// ============================================================
// Upload API / 上传接口
// ============================================================

/** Upload attachment params / 上传附件参数 */
export interface UploadAttachmentParams {
  /** File / 文件 */
  file: Blob | File;
  /** Visibility, default private / 可见性，默认 private */
  visibility?: 'private' | 'public';
  /** Business type (e.g. avatar, document) / 业务类型 */
  business_type?: string;
  /** Business ID / 业务 ID */
  business_id?: number;
}

/** Upload attachment response (backend nested structure) / 上传附件响应 */
export interface UploadAttachmentResponse {
  attachment: AttachmentInfoRaw;
  url: string;
  used_bytes: number;
}

/** Chunk upload init response / 分片上传初始化响应 */
export interface ChunkUploadInitResponse {
  upload_id: string;
  filename: string;
  total_size: number;
  chunk_size: number;
  chunk_count: number;
  uploaded_chunks: number[];
  uploaded_bytes: number;
  progress: number;
}

/** Chunk upload response / 分片上传响应 */
export interface ChunkUploadResponse {
  upload_id: string;
  filename: string;
  total_size: number;
  chunk_size: number;
  chunk_count: number;
  uploaded_chunks: number[];
  uploaded_bytes: number;
  progress: number;
}

/**
 * Normal upload attachment / 普通上传附件
 * POST /tenant/attachments/upload
 *
 * Permission: attachment:upload / 权限: attachment:upload
 * @internal
 */
async function uploadAttachmentApi(
  params: UploadAttachmentParams,
  onProgress?: (progress: { percent: number }) => void,
  options?: ApiRequestOptions,
): Promise<UploadAttachmentResponse> {
  const { file, visibility = 'private', business_type, business_id } = params;

  const uploadData: { [key: string]: Blob | File | string; file: Blob | File } =
    { file };
  if (visibility) uploadData.visibility = visibility;
  if (business_type) uploadData.business_type = business_type;
  if (business_id) uploadData.business_id = String(business_id);

  return requestClient.upload<UploadAttachmentResponse>(
    `${API_PREFIX}/upload`,
    uploadData,
    {
      ...options,
      timeout: options?.timeout ?? FILE_UPLOAD_TIMEOUT_MS,
      onUploadProgress: onProgress
        ? (progressEvent) => {
            const percent = progressEvent.total
              ? Math.round((progressEvent.loaded * 100) / progressEvent.total)
              : 0;
            onProgress({ percent });
          }
        : undefined,
    },
  );
}

/**
 * Init chunk upload / 初始化分片上传
 * POST /tenant/attachments/chunk/init
 */
export async function initChunkUploadApi(
  params: {
    business_id?: number;
    business_type?: string;
    chunk_size?: number;
    filename: string;
    mime_type: string;
    total_size: number;
    visibility?: 'private' | 'public';
  },
  options?: ApiRequestOptions,
): Promise<ChunkUploadInitResponse> {
  const { data } = await requestClient.post<{ data: ChunkUploadInitResponse }>(
    `${API_PREFIX}/chunk/init`,
    params,
    options,
  );
  return data;
}

/**
 * Upload chunk / 上传分片
 * POST /tenant/attachments/chunk/{upload_id}
 */
export async function uploadChunkApi(
  uploadId: string,
  chunkIndex: number,
  chunk: Blob,
  onProgress?: (progress: { percent: number }) => void,
  options?: ApiRequestOptions,
): Promise<ChunkUploadResponse> {
  const formData = {
    chunk_index: String(chunkIndex),
    file: chunk,
  };

  const { data } = await requestClient.upload<{ data: ChunkUploadResponse }>(
    `${API_PREFIX}/chunk/${uploadId}`,
    formData,
    {
      ...options,
      timeout: options?.timeout ?? FILE_UPLOAD_TIMEOUT_MS,
      onUploadProgress: onProgress
        ? (progressEvent) => {
            const percent = progressEvent.total
              ? Math.round((progressEvent.loaded * 100) / progressEvent.total)
              : 0;
            onProgress({ percent });
          }
        : undefined,
    },
  );
  return data;
}

/**
 * Complete chunk upload / 完成分片上传
 * POST /tenant/attachments/chunk/{upload_id}/complete
 */
export async function completeChunkUploadApi(
  uploadId: string,
  options?: ApiRequestOptions,
): Promise<UploadAttachmentResponse> {
  return requestClient.post<UploadAttachmentResponse>(
    `${API_PREFIX}/chunk/${uploadId}/complete`,
    {},
    {
      ...options,
      cancelDuplicateRequest: false,
      timeout: options?.timeout ?? FILE_UPLOAD_FINALIZE_TIMEOUT_MS,
    },
  );
}

/**
 * Get chunk upload status / 获取分片上传状态
 * GET /tenant/attachments/chunk/{upload_id}/status
 */
export async function getChunkUploadStatusApi(
  uploadId: string,
  options?: ApiRequestOptions,
): Promise<ChunkUploadResponse> {
  const { data } = await requestClient.get<{ data: ChunkUploadResponse }>(
    `${API_PREFIX}/chunk/${uploadId}/status`,
    options,
  );
  return data;
}

/**
 * Cancel chunk upload / 取消分片上传
 * DELETE /tenant/attachments/chunk/{upload_id}
 */
export async function cancelChunkUploadApi(
  uploadId: string,
  options?: ApiRequestOptions,
): Promise<void> {
  await requestClient.delete(`${API_PREFIX}/chunk/${uploadId}`, options);
}

/** Batch upload single file result / 批量上传单文件结果 */
export interface BatchUploadItemResult {
  filename: string;
  success: boolean;
  attachment?: AttachmentInfoRaw;
  url?: string;
  error?: string;
}

/** Batch upload response / 批量上传响应 */
export interface BatchUploadResponse {
  items: BatchUploadItemResult[];
  success_count: number;
  failure_count: number;
  used_bytes: number;
}

/**
 * Batch upload attachments / 批量上传附件
 * POST /tenant/attachments/batch-upload
 *
 * Submit multiple files at once (max 20), single failure won't affect others.
 * 一次提交多个文件（最多 20 个），单文件失败不影响其他。
 * For large files, use multiple smartUploadFile calls instead.
 *
 * Permission: attachment:upload / 权限: attachment:upload
 */
export async function batchUploadAttachmentsApi(
  params: {
    business_id?: number;
    business_type?: string;
    files: File[];
    visibility?: 'private' | 'public';
  },
  options?: ApiRequestOptions,
): Promise<BatchUploadResponse> {
  const { files, visibility = 'private', business_type, business_id } = params;
  const formData = new FormData();
  for (const file of files) {
    formData.append('files', file);
  }
  if (visibility) formData.append('visibility', visibility);
  if (business_type) formData.append('business_type', business_type);
  if (business_id) formData.append('business_id', String(business_id));
  return requestClient.post<BatchUploadResponse>(
    `${API_PREFIX}/batch-upload`,
    formData,
    {
      ...options,
      headers: { 'Content-Type': 'multipart/form-data' },
      cancelDuplicateRequest: false,
      timeout: options?.timeout ?? FILE_UPLOAD_FINALIZE_TIMEOUT_MS,
    },
  );
}

/** Preflight response / 预检响应 */
export interface PreflightResponse {
  exists: boolean;
  attachment: AttachmentInfoRaw | null;
  url: null | string;
  used_bytes: null | number;
}

/** Upload rules response / 上传规则响应 */
export interface UploadRulesResponse {
  allowed_extensions: string;
  denied_extensions: string;
  max_file_size_mb: number;
  supported_visibilities: StorageVisibility[];
}

/**
 * Preflight check if file exists (instant upload) / 预检文件是否已存在（秒传检查）
 * POST /tenant/attachments/preflight
 */
export async function preflightCheckApi(
  params: {
    filename: string;
    hash: string;
    size: number;
    visibility?: 'private' | 'public';
  },
  options?: ApiRequestOptions,
): Promise<PreflightResponse> {
  return requestClient.post<PreflightResponse>(
    `${API_PREFIX}/preflight`,
    params,
    { ...options, timeout: options?.timeout ?? FILE_PREFLIGHT_TIMEOUT_MS },
  );
}

/**
 * Get upload rules / 获取上传规则
 * GET /tenant/attachments/upload-rules
 */
export async function getUploadRulesApi(
  options?: ApiRequestOptions,
): Promise<UploadRulesResponse> {
  return requestClient.get<UploadRulesResponse>(
    `${API_PREFIX}/upload-rules`,
    options,
  );
}

/**
 * Smart upload file (auto-select normal or chunk upload) / 智能上传文件
 *
 * Flow / 流程：
 * 1. Compute SHA-256 hash (progress 0~5%) / 计算文件哈希
 * 2. Preflight check for instant upload (progress 5%) / 预检秒传
 * 3. If miss → select normal/chunk upload by file size (progress 5~100%) / 根据大小选择上传方式
 */
export async function smartUploadFile(
  params: UploadAttachmentParams,
  onProgress?: (progress: { percent: number }) => void,
  options?: ApiRequestOptions,
): Promise<UploadAttachmentResponse> {
  const file = params.file as File;
  const CHUNK_SIZE = 5 * 1024 * 1024; // 5MB
  const CHUNK_THRESHOLD = 10 * 1024 * 1024; // 10MB
  const HASH_PROGRESS_END = 5; // Hash computation progress 0~5% / 哈希计算占总进度的 0~5%

  // ===== Step 1: Compute file hash / 第一步：计算文件哈希 =====
  const fileHash = await computeFileHash(file, {
    onProgress: (pct) => {
      onProgress?.({ percent: Math.round((pct / 100) * HASH_PROGRESS_END) });
    },
    signal: options?.signal,
  });

  // ===== Step 2: Preflight (instant upload, only when hash available) / 第二步：预检 =====
  onProgress?.({ percent: HASH_PROGRESS_END });
  options?.signal?.throwIfAborted();
  if (fileHash) {
    const preflight = await preflightCheckApi(
      {
        hash: fileHash,
        filename: file.name,
        size: file.size,
        visibility: params.visibility ?? 'private',
      },
      options,
    );
    const attachment = checkedPreflight(preflight, options?.signal);
    if (attachment) {
      onProgress?.({ percent: 100 });
      return {
        attachment,
        url: preflight.url ?? '',
        used_bytes: preflight.used_bytes ?? 0,
      };
    }
  }

  // Qiniu gets a browser form; other drivers explicitly opt out and retain the
  // existing application upload path. A real direct upload failure is surfaced.
  try {
    const { business_type, business_id, visibility = 'private' } = params;
    const ticket = await initDirectUploadApi(
      '/tenant/attachments',
      {
        filename: file.name,
        size: file.size,
        mime_type: file.type,
        hash: fileHash || undefined,
        visibility,
        business_type,
        business_id,
      },
      options,
    );
    const directResult = await uploadDirectObject(ticket, file, {
      signal: options?.signal,
      onProgress: onProgress
        ? (progress) => onProgress({ percent: 5 + Math.round(progress.percent * 0.95) })
        : undefined,
    });
    onProgress?.({ percent: 100 });
    return directResult as UploadAttachmentResponse;
  } catch (error) {
    if (!isDirectUploadUnsupported(error)) throw error;
  }

  // ===== Step 3: Actual upload / 第三步：实际上传 =====
  const uploadProgressStart = HASH_PROGRESS_END;
  const uploadProgressRange = 100 - uploadProgressStart;

  /** Map upload progress (0~100) to total progress (5%~100%) / 映射上传进度到总进度 */
  const mapProgress = (uploadPercent: number) => {
    return Math.round(
      uploadProgressStart + (uploadPercent / 100) * uploadProgressRange,
    );
  };

  // Small file: direct upload / 小文件直接上传
  if (file.size <= CHUNK_THRESHOLD) {
    return uploadAttachmentApi(
      params,
      onProgress
        ? (p) => onProgress({ percent: mapProgress(p.percent) })
        : undefined,
      options,
    );
  }

  // Large file: chunk upload (with per-chunk progress) / 大文件分片上传
  const { visibility = 'private', business_type, business_id } = params;

  // 1. Initialize / 初始化
  const initResult = await initChunkUploadApi(
    {
      filename: file.name,
      total_size: file.size,
      chunk_size: CHUNK_SIZE,
      mime_type: file.type,
      visibility,
      business_type,
      business_id,
    },
    options,
  );

  const { upload_id, uploaded_chunks } = initResult;
  const totalChunks = Math.ceil(file.size / CHUNK_SIZE);
  let completedBytes = 0;

  // Count already uploaded chunk bytes / 统计已上传分片的字节数
  for (const idx of uploaded_chunks) {
    completedBytes += Math.min(CHUNK_SIZE, file.size - idx * CHUNK_SIZE);
  }

  // 2. Upload chunks / 上传分片
  for (let i = 0; i < totalChunks; i++) {
    if (options?.signal?.aborted) {
      try {
        await cancelChunkUploadApi(upload_id);
      } catch {
        // ignore / 忽略非关键错误
      }
      throw new Error('Upload cancelled');
    }

    if (uploaded_chunks.includes(i)) {
      continue;
    }

    const start = i * CHUNK_SIZE;
    const end = Math.min(start + CHUNK_SIZE, file.size);
    const chunk = file.slice(start, end);
    const chunkSize = end - start;

    await uploadChunkApi(
      upload_id,
      i,
      chunk,
      onProgress
        ? (chunkProgress) => {
            const chunkBytes = (chunkProgress.percent / 100) * chunkSize;
            const totalBytes = completedBytes + chunkBytes;
            const uploadPercent = Math.round((totalBytes / file.size) * 100);
            onProgress({ percent: mapProgress(Math.min(uploadPercent, 99)) });
          }
        : undefined,
      options,
    );

    completedBytes += chunkSize;
  }

  // 3. Complete upload / 完成上传
  const result = await completeChunkUploadApi(upload_id, options);
  onProgress?.({ percent: 100 });
  return result;
}
