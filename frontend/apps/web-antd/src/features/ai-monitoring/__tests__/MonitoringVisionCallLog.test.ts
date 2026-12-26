// @vitest-environment happy-dom
// Test type: behavioral. Use synthetic read models with real list slots,
// detail switching and localized messages. No model or tool is executed.
import type {
  MonitoringCallLogInfo,
  MonitoringScope,
  MonitoringVisionInfo,
} from '../api';

import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent, markRaw } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import enAdmin from '../../../locales/langs/en-US/admin/ai.json';
import enTenant from '../../../locales/langs/en-US/tenant/ai.json';
import zhAdmin from '../../../locales/langs/zh-CN/admin/ai.json';
import zhTenant from '../../../locales/langs/zh-CN/tenant/ai.json';
import {
  isVisionCall,
  visionUsage,
} from '../pages/monitoring-call-log/monitoring-vision';
import MonitoringCallLogsGridCard from '../pages/monitoring-call-log/MonitoringCallLogsGridCard.vue';
import MonitoringCallLogDrawerShell from '../pages/MonitoringCallLogDrawerShell.vue';

const { detail, rootCause } = vi.hoisted(() => ({
  detail: vi.fn(),
  rootCause: vi.fn(),
}));

vi.mock('../api', () => ({ getMonitoringCallLogDetail: detail }));
vi.mock('#/api/admin/ai-runtime', () => ({
  getAIRuntimeRootCauseApi: rootCause,
}));
vi.mock('#/utils/common', () => ({
  formatDate: String,
  formatRelativeTime: String,
}));
vi.mock('#/utils/image', () => ({ toAvatarDisplayUrl: String }));
vi.mock('@vben/icons', () => ({ IconifyIcon: { template: '<i />' } }));
vi.mock('#/components/business/identity-display', () => ({
  createIdentityDisplayModel: (value: unknown) => value,
  getIdentityDetailTypeLabel: String,
  IdentitySummaryCard: { template: '<div />' },
}));
vi.mock('#/views/_shared/identity/IdentityTrigger.vue', () => ({
  default: { template: '<button class="actor-profile">Profile</button>' },
}));
vi.mock('ant-design-vue', () => {
  const frame = { template: '<div><slot /></div>' };
  return {
    Card: frame,
    Drawer: frame,
    Empty: frame,
    Spin: frame,
    Tag: frame,
    Tooltip: frame,
  };
});
vi.mock('#/locales', () => ({
  $t: (key: string) => {
    const [scope, ...fields] = key.split('.');
    let result: unknown = { ai: scope === 'admin' ? zhAdmin : enTenant };
    for (const field of fields)
      result = (result as Record<string, unknown>)?.[field];
    return typeof result === 'string' ? result : key;
  },
}));

const legacy: MonitoringCallLogInfo = {
  caller_id: null,
  caller_name: 'Default administrator',
  caller_type: 'tenant_admin',
  cost: 0,
  created_at: '2026-01-01T10:00:00Z',
  error_message: 'private-provider-error',
  id: 10,
  input_tokens: 0,
  latency_ms: 59_776,
  model_name: 'Sample vision model',
  output_tokens: 0,
  request_data: {
    call_type: 'internal_tool',
    internal: true,
    task: 'business_vision',
  },
  request_type: 'chat',
  response_data: { error_type: 'CancelledError' },
  status: 'failed',
  tenant_id: 4,
  tenant_name: 'Fixture team',
  total_tokens: 0,
};

function projected(
  trigger: MonitoringVisionInfo['trigger'],
): MonitoringCallLogInfo {
  return {
    ...legacy,
    caller_display_name: 'Sample operator',
    caller_id: 8,
    caller_username: 'operator-8',
    cost: 0.000_001,
    input_tokens: 16,
    is_business_vision: true,
    output_tokens: 0,
    request_data: null,
    response_data: null,
    total_tokens: 16,
    usage_known: true,
    vision: {
      job_id: 27,
      outcome: 'invalid_response',
      trigger,
      usage_known: true,
      usage_mode: 'actual',
    },
  };
}

function drawer(scope: MonitoringScope, log: MonitoringCallLogInfo) {
  detail.mockResolvedValueOnce(log);
  return mount(MonitoringCallLogDrawerShell, {
    props: {
      i18nPrefix: `${scope}.ai.callLog`,
      logId: log.id,
      open: true,
      scope,
    },
  });
}

function grid(row: MonitoringCallLogInfo) {
  const gridComponent = defineComponent({
    setup: () => ({ row }),
    template: `<div>
      <slot name="agent_cell" :row="row" />
      <slot name="model_cell" :row="row" />
      <slot name="caller_cell" :row="row" />
      <slot name="requestType_cell" :row="row" />
      <slot name="status_cell" :row="row" />
      <slot name="totalTokens_cell" :row="row" />
      <slot name="cost_cell" :row="row" />
    </div>`,
  });
  return mount(MonitoringCallLogsGridCard, {
    props: {
      bodyStyle: {},
      gridComponent: markRaw(gridComponent),
      i18nPrefix: 'admin.ai.callLog',
      scope: 'admin',
    },
  });
}

describe('visual call logs', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('ignores late conversation detail after switching to a visual job', async () => {
    let release!: (log: MonitoringCallLogInfo) => void;
    const late = new Promise<MonitoringCallLogInfo>((resolve) => {
      release = resolve;
    });
    detail.mockReturnValueOnce(late);
    const screen = mount(MonitoringCallLogDrawerShell, {
      props: {
        i18nPrefix: 'admin.ai.callLog',
        logId: 10,
        open: true,
        scope: 'admin',
      },
    });
    detail.mockResolvedValueOnce({ ...projected('manual'), id: 11 });
    await screen.setProps({ logId: 11 });
    await flushPromises();
    expect(screen.text()).toContain('手动发起');
    release({ ...legacy, request_data: { content: 'late private chat' } });
    await flushPromises();
    expect(screen.text()).toContain('手动发起');
    expect(screen.text()).toContain('#11');
    expect(screen.text()).not.toContain('late private chat');
    expect(rootCause).not.toHaveBeenCalled();
  });

  it('keeps the complete vision vocabulary in both scopes and languages', () => {
    expect(zhTenant.callLog.vision).toEqual(zhAdmin.callLog.vision);
    expect(enTenant.callLog.vision).toEqual(enAdmin.callLog.vision);
    expect(Object.keys(enAdmin.callLog.vision)).toEqual(
      Object.keys(zhAdmin.callLog.vision),
    );
  });

  it.each(['admin', 'tenant'] as const)(
    'recognizes an old cancellation without inferring a caller or a bill in %s',
    async (scope) => {
      const screen = drawer(scope, legacy);
      await flushPromises();
      const text = screen.text();
      expect(text).toContain(scope === 'admin' ? '已中断' : 'Interrupted');
      expect(text).toContain(scope === 'admin' ? '未记录' : 'Not recorded');
      expect(text).toContain(scope === 'admin' ? '未知' : 'Unknown');
      expect(text).toContain('59776 ms');
      expect(text).not.toMatch(
        /Default administrator|private-provider-error|CancelledError|business_vision|chat|timeout|超时|\$0/,
      );
      expect(screen.find('pre, .actor-profile').exists()).toBe(false);
      expect(rootCause).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['manual', '手动发起', '发起账号'],
    ['automatic', '系统自动', '启用人'],
  ] as const)(
    'shows a %s job with its verified actor and measured invalid reply',
    async (trigger, mode, who) => {
      const log = projected(trigger);
      const screen = drawer('admin', log);
      await flushPromises();
      const list = grid(log);
      for (const view of [list, screen]) {
        expect(view.text()).toContain(mode);
        expect(view.text()).toContain('#27');
        expect(view.text()).toContain('Sample operator');
        expect(view.text()).toContain('结果无效');
        expect(view.text()).toContain('$0.000001');
        expect(view.text()).not.toContain('chat');
      }
      expect(screen.text()).toContain(who);
      expect(screen.text()).toContain('operator-8');
      expect(screen.text()).toContain('模型返回的结果不符合要求');
      expect(rootCause).not.toHaveBeenCalled();
    },
  );

  it('never renders default roles and historical zeroes in a list with unknown usage', () => {
    const list = grid({
      ...legacy,
      is_business_vision: true,
      request_data: null,
      response_data: null,
      usage_known: false,
      vision: {
        job_id: null,
        outcome: 'interrupted',
        trigger: null,
        usage_known: false,
        usage_mode: null,
      },
    });
    expect(list.text()).toContain('后台视觉任务');
    expect(list.text()).toContain('已中断');
    expect(list.text()).toContain('未记录');
    expect(list.text().match(/未知/g)).toHaveLength(2);
    expect(list.text()).not.toMatch(
      /Default administrator|chat|0 总 Tokens|\$0/,
    );
    expect(list.find('.actor-profile').exists()).toBe(false);
  });

  it('distinguishes an actual zero price from estimated, unmeasured and absent values', () => {
    const log = { ...projected('manual'), cost: 0 };
    const usage = (overrides: Partial<MonitoringCallLogInfo>) =>
      visionUsage({ ...log, ...overrides }, 'admin.ai.callLog');
    expect(usage({})).toEqual({
      cost: '$0.000000',
      input: '16',
      output: '0',
      total: '16',
    });
    expect(usage({ usage_mode: 'estimated' }).cost).toBe('未知');
    expect(usage({ usage_known: false }).total).toBe('未知');
    expect(usage({ cost: null }).cost).toBe('未知');
  });

  it.each(['admin', 'tenant'] as const)(
    'preserves ordinary chat and its diagnostic scope in %s',
    async (scope) => {
      const chat = {
        ...legacy,
        cost: 0.0275,
        is_business_vision: false,
        request_data: { task: 'business_vision', message: 'ordinary prompt' },
        response_data: { content: 'ordinary reply' },
        trace_id: 'trace-chat',
      };
      expect(isVisionCall(chat)).toBe(false);
      const list = grid(chat);
      expect(list.text()).toContain('chat');
      expect(list.text()).toContain('$0.0275');
      expect(list.find('.actor-profile').exists()).toBe(true);
      rootCause.mockResolvedValueOnce({ status: 'success' });
      const screen = drawer(scope, chat);
      await flushPromises();
      expect(screen.text()).toContain('ordinary prompt');
      expect(screen.text()).toContain('ordinary reply');
      if (scope === 'admin') {
        expect(rootCause).toHaveBeenCalledExactlyOnceWith({
          call_log_id: 10,
          trace_id: 'trace-chat',
        });
      } else {
        expect(rootCause).not.toHaveBeenCalled();
      }
    },
  );
});
