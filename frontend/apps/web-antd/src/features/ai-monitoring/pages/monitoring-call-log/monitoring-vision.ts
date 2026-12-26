import type { MonitoringCallLogInfo, MonitoringVisionInfo } from '../../api';

import { $t } from '#/locales';

// Older detail responses have no projection. Only the complete internal
// envelope is a visual call; ordinary chat text is never classification input.
export function isVisionCall(log: MonitoringCallLogInfo) {
  const request = log.request_data;
  return (
    log.is_business_vision === true ||
    log.activity_type === 'business_vision' ||
    (request?.internal === true &&
      request.call_type === 'internal_tool' &&
      request.task === 'business_vision')
  );
}

function positiveId(value?: null | number) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
    ? value
    : null;
}

function outcomeOf(
  log: MonitoringCallLogInfo,
): MonitoringVisionInfo['outcome'] {
  switch (log.vision?.outcome) {
    case 'failed':
    case 'interrupted':
    case 'invalid_response':
    case 'success':
    case 'timeout': {
      return log.vision.outcome;
    }
    default: {
      if (log.response_data?.error_type === 'CancelledError')
        return 'interrupted';
      if (log.status === 'success' || log.status === 'timeout')
        return log.status;
      return 'failed';
    }
  }
}

export function visionAccount(log: MonitoringCallLogInfo) {
  const id = positiveId(log.caller_id);
  if (!id) return null;

  const username = log.caller_username?.trim();
  const name =
    log.caller_display_name?.trim() ||
    log.caller_nickname?.trim() ||
    username ||
    log.caller_name?.trim();
  return {
    name: name || `#${id}`,
    username: username && username !== name ? username : null,
  };
}

export function visionTrigger(log: MonitoringCallLogInfo) {
  const trigger = log.vision?.trigger;
  return trigger === 'manual' || trigger === 'automatic' ? trigger : 'unknown';
}

export function visionBatch(log: MonitoringCallLogInfo) {
  return positiveId(log.vision?.job_id);
}

export function visionStatus(log: MonitoringCallLogInfo, prefix: string) {
  const outcome = outcomeOf(log);
  return {
    color: {
      failed: 'error',
      interrupted: 'warning',
      invalid_response: 'error',
      success: 'success',
      timeout: 'warning',
    }[outcome],
    explanation:
      outcome === 'success' ? null : $t(`${prefix}.vision.reason.${outcome}`),
    label: $t(`${prefix}.vision.status.${outcome}`),
  };
}

export function visionUsage(log: MonitoringCallLogInfo, prefix: string) {
  // An estimated or missing measurement may have been stored as zero.
  // Preserve real measured zeroes, including zero output on an invalid reply.
  const known =
    (log.vision?.usage_known ?? log.usage_known) === true &&
    log.usage_known !== false &&
    log.vision?.usage_mode !== 'estimated' &&
    log.usage_mode !== 'estimated';
  const unknown = $t(`${prefix}.vision.unknown`);
  const tokens = (value: null | number) =>
    known && value !== null && Number.isSafeInteger(value) && value >= 0
      ? value.toLocaleString()
      : unknown;
  const cost =
    known && log.cost !== null && Number.isFinite(log.cost) && log.cost >= 0
      ? `$${log.cost.toFixed(6)}`
      : unknown;
  return {
    cost,
    input: tokens(log.input_tokens),
    output: tokens(log.output_tokens),
    total: tokens(log.total_tokens),
  };
}
