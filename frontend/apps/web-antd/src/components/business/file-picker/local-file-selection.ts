import { formatFileSize } from '#/utils/file';

interface LocalSelectionOptions {
  accept: string;
  imageOnly: boolean;
  maxCount: number;
  maxFileSize: number;
  multiple: boolean;
  translate: (key: string, params?: Record<string, unknown>) => string;
}

export function acceptsFileType(
  name: string,
  mimeType: string,
  accept: string,
): boolean {
  if (!accept || accept === '*') return true;
  return accept.split(',').some((part) => {
    const pattern = part.trim().toLowerCase();
    const type = mimeType.toLowerCase();
    const fileName = name.toLowerCase();
    if (pattern.startsWith('.')) return fileName.endsWith(pattern);
    if (pattern.endsWith('/*')) return type.startsWith(pattern.slice(0, -1));
    return type === pattern;
  });
}

export function selectLocalFiles(
  existing: File[],
  incoming: File[],
  options: LocalSelectionOptions,
): { files: File[]; rejected: string[] } {
  const files = options.multiple ? [...existing] : [];
  const rejected: string[] = [];
  for (const file of incoming) {
    let reason = '';
    if (!file.name.trim()) {
      reason = options.translate('shared.filePicker.invalidFileName');
    } else if (file.size > options.maxFileSize) {
      reason = options.translate('shared.filePicker.fileTooLarge', {
        maxSize: formatFileSize(options.maxFileSize),
      });
    } else if (
      (options.imageOnly && !file.type.startsWith('image/')) ||
      !acceptsFileType(file.name, file.type, options.accept)
    ) {
      reason = options.translate('shared.filePicker.localTypeRejected');
    } else if (files.length >= (options.multiple ? options.maxCount : 1)) {
      reason = options.translate('shared.filePicker.maxCountExceeded', {
        count: options.multiple ? options.maxCount : 1,
      });
    }
    if (reason) {
      rejected.push(`${file.name}: ${reason}`);
    } else {
      files.push(file);
    }
  }
  return { files, rejected };
}
