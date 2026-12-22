// @vitest-environment happy-dom

import type { AttachmentInfo, StorageVisibility } from '#/types/attachment';

import { mount } from '@vue/test-utils';
import { defineComponent, h, nextTick, ref } from 'vue';

import { beforeEach, describe, expect, it, vi } from 'vitest';

import FilePicker from '../FilePicker.vue';

type UploadTask = {
  error?: string;
  file: { type: string };
  name: string;
  percent: number;
  size: number;
  status: 'error' | 'pending' | 'success' | 'uploading';
  uid: string;
  visibility: StorageVisibility;
};

const ModalStub = defineComponent({
  name: 'ModalStub',
  props: {
    contentClass: {
      default: '',
      type: String,
    },
    footer: Boolean,
    footerClass: {
      default: '',
      type: String,
    },
    title: {
      default: '',
      type: String,
    },
    headerClass: {
      default: '',
      type: String,
    },
    zIndex: {
      default: undefined,
      type: Number,
    },
  },
  setup(props, { slots }) {
    return () =>
      h('div', { 'data-testid': 'modal' }, [
        h(
          'div',
          { 'data-testid': 'modal-header', class: props.headerClass },
          slots.title?.() ?? props.title,
        ),
        h(
          'div',
          { 'data-testid': 'modal-content', class: props.contentClass },
          slots.default?.(),
        ),
        ...(props.footer
          ? [
              h(
                'div',
                { 'data-testid': 'modal-footer', class: props.footerClass },
                slots.footer?.(),
              ),
            ]
          : []),
      ]);
  },
});

const buildCoreState = () => ({
  Modal: ModalStub,
  cancelTask: vi.fn(),
  categoryFilter: ref(''),
  categoryOptions: ref([]),
  clearCompletedTasks: vi.fn(),
  clearErrors: vi.fn(),
  currentPage: ref(1),
  effectiveMaxFileSize: ref(1024),
  effectiveUploadVisibility: ref<StorageVisibility | undefined>('private'),
  errorCount: ref(0),
  files: ref<AttachmentInfo[]>([]),
  getPreviewUrl: vi.fn(() => ''),
  handleCategoryChange: vi.fn(),
  handleConfirm: vi.fn(),
  handleCustomUpload: vi.fn(),
  handleFileClick: vi.fn(),
  handlePageChange: vi.fn(),
  handleSearch: vi.fn(),
  isDragOver: ref(false),
  isImage: vi.fn(() => false),
  loadUploadRules: vi.fn(),
  loading: ref(false),
  modalApi: {
    close: vi.fn(),
    open: vi.fn(),
  },
  onModalDragEnter: vi.fn(),
  onModalDragLeave: vi.fn(),
  onModalDragOver: vi.fn(),
  onModalDrop: vi.fn(),
  openPreview: vi.fn(),
  pageSize: ref(18),
  previewUrl: ref(''),
  previewVisible: ref(false),
  retryAllErrors: vi.fn(),
  retryTask: vi.fn(),
  searchKeyword: ref(''),
  selectedIds: ref(new Set<number>()),
  selectedUploadVisibility: ref<StorageVisibility>(),
  showCategoryFilter: ref(false),
  snapshotUploadSelection: vi.fn(),
  supportedUploadVisibilities: ref<StorageVisibility[]>([]),
  total: ref(0),
  uploadRulesLoading: ref(false),
  uploadTasks: ref<UploadTask[]>([]),
  uploadingCount: ref(0),
  viewMode: ref<'grid' | 'list'>('grid'),
});

type FilePickerCoreState = ReturnType<typeof buildCoreState>;

const createCoreState = (
  overrides: Partial<FilePickerCoreState> = {},
): FilePickerCoreState => ({
  ...buildCoreState(),
  ...overrides,
});

const coreState = {
  current: createCoreState(),
};

const mountFilePicker = (options: Parameters<typeof mount>[1] = {}) =>
  mount(FilePicker, {
    ...options,
    global: {
      ...options.global,
      mocks: {
        $t: (key: string) => key,
        ...options.global?.mocks,
      },
    },
  });

vi.mock('../use-file-picker-core', () => ({
  useFilePickerCore: () => coreState.current,
}));

vi.mock('#/locales', () => ({
  $t: (key: string) => key,
}));

vi.mock('#/utils/common', () => ({
  formatDate: () => '2026-01-01',
}));

vi.mock('#/utils/file', () => ({
  formatFileSize: () => '1MB',
  getFileIcon: () => 'file-icon',
}));

vi.mock('@vben/icons', () => ({
  IconifyIcon: defineComponent({
    name: 'IconifyIconStub',
    props: {
      icon: {
        default: '',
        type: String,
      },
    },
    setup(props) {
      return () => h('span', { 'data-icon': props.icon });
    },
  }),
}));

vi.mock('ant-design-vue', () => {
  const Button = defineComponent({
    name: 'ButtonStub',
    props: {
      disabled: {
        default: false,
        type: Boolean,
      },
    },
    setup(props, { slots }) {
      return () => h('button', { disabled: props.disabled }, slots.default?.());
    },
  });

  const Checkbox = defineComponent({
    name: 'CheckboxStub',
    props: {
      checked: {
        default: false,
        type: Boolean,
      },
    },
    setup(props) {
      return () =>
        h('input', {
          checked: props.checked,
          type: 'checkbox',
        });
    },
  });

  const Input = defineComponent({
    name: 'InputStub',
    props: {
      value: {
        default: '',
        type: String,
      },
      placeholder: {
        default: '',
        type: String,
      },
    },
    setup(props, { slots }) {
      return () =>
        h('label', [
          slots.prefix?.(),
          h('input', { placeholder: props.placeholder, value: props.value }),
        ]);
    },
  });

  const Select = defineComponent({
    name: 'SelectStub',
    props: {
      value: {
        default: '',
        type: String,
      },
      options: {
        default: () => [],
        type: Array,
      },
    },
    setup(props) {
      return () =>
        h(
          'select',
          { value: props.value },
          (props.options as Array<{ label?: string; value?: string }>).map(
            (option) =>
              h(
                'option',
                { value: option.value ?? option.label ?? '' },
                option.label ?? option.value ?? '',
              ),
          ),
        );
    },
  });

  const Pagination = defineComponent({
    name: 'PaginationStub',
    setup() {
      return () => h('div', { 'data-testid': 'pagination' });
    },
  });

  const Progress = defineComponent({
    name: 'ProgressStub',
    props: {
      percent: {
        default: 0,
        type: Number,
      },
    },
    setup(props) {
      return () => h('div', { 'data-percent': String(props.percent) });
    },
  });

  const Row = defineComponent({
    name: 'RowStub',
    setup(_, { slots }) {
      return () => h('div', slots.default?.());
    },
  });

  const Col = defineComponent({
    name: 'ColStub',
    props: {
      xs: { required: true, type: Number },
      sm: { required: true, type: Number },
      md: { required: true, type: Number },
      lg: { required: true, type: Number },
    },
    setup(props, { slots }) {
      return () =>
        h(
          'div',
          {
            'data-xs': props.xs,
            'data-sm': props.sm,
            'data-md': props.md,
            'data-lg': props.lg,
          },
          slots.default?.(),
        );
    },
  });

  const Spin = defineComponent({
    name: 'SpinStub',
    setup(_, { slots }) {
      return () => h('div', slots.default?.());
    },
  });

  const Tag = defineComponent({
    name: 'TagStub',
    setup(_, { slots }) {
      return () => h('span', slots.default?.());
    },
  });

  const Tooltip = defineComponent({
    name: 'TooltipStub',
    setup(_, { slots }) {
      return () => h('span', slots.default?.());
    },
  });

  const Image = defineComponent({
    name: 'ImageStub',
    props: {
      src: {
        default: '',
        type: String,
      },
      alt: {
        default: '',
        type: String,
      },
      preview: {
        default: undefined,
        type: Object,
      },
    },
    setup(props) {
      return () => h('img', { alt: props.alt, src: props.src });
    },
  });

  const UploadDragger = defineComponent({
    name: 'UploadDraggerStub',
    props: {
      customRequest: {
        default: undefined,
        type: Function,
      },
      disabled: Boolean,
    },
    setup(props, { slots }) {
      return () =>
        h(
          'button',
          {
            'data-testid': 'upload-dragger',
            disabled: props.disabled,
            onDrop: (event: DragEvent) => {
              for (const file of event.dataTransfer?.files ?? []) {
                props.customRequest?.({ file });
              }
            },
          },
          slots.default?.(),
        );
    },
  });

  return {
    Button,
    Checkbox,
    Col,
    Image,
    Input,
    Pagination,
    Progress,
    Row,
    Select,
    Spin,
    Tag,
    Tooltip,
    Upload: {
      Dragger: UploadDragger,
    },
  };
});

describe('filePicker shell slice', () => {
  beforeEach(() => {
    coreState.current = createCoreState();
  });

  it('keeps the modal below image preview controls in regular and local modes', () => {
    for (const localOnly of [false, true]) {
      const wrapper = mountFilePicker({ props: { localOnly } });
      expect(wrapper.getComponent(ModalStub).props('zIndex')).toBe(2001);

      if (!localOnly) {
        const preview = wrapper
          .getComponent({ name: 'ImageStub' })
          .props('preview') as Record<string, unknown>;
        expect(preview).not.toHaveProperty('zIndex');
        expect(preview).toHaveProperty('visible', false);
        expect(preview).toHaveProperty('onVisibleChange');
      }
    }
  });

  it.each(['Dragger zone', 'outer modal whitespace'])(
    'queues a drop only once in the %s',
    async (dropTarget) => {
      const queuedFiles: File[] = [];
      coreState.current.onModalDrop = vi.fn((event: DragEvent) => {
        event.preventDefault();
        event.stopPropagation();
        queuedFiles.push(...(event.dataTransfer?.files ?? []));
      });

      const wrapper = mountFilePicker();
      const files = [
        new File(['a'], 'E.txt'),
        new File(['b'], 'F.txt'),
        new File(['c'], 'D.txt'),
      ];
      const target =
        dropTarget === 'Dragger zone'
          ? wrapper.get('[data-testid="upload-dragger"]')
          : wrapper.get(String.raw`.relative.flex.min-h-\[520px\]`);

      await target.trigger('drop', {
        dataTransfer: { files, types: ['Files'] },
      });

      expect(coreState.current.onModalDrop).toHaveBeenCalledOnce();
      expect(queuedFiles).toEqual(files);
      expect(queuedFiles.map((file) => file.name)).toEqual([
        'E.txt',
        'F.txt',
        'D.txt',
      ]);
      expect(coreState.current.handleCustomUpload).not.toHaveBeenCalled();
      wrapper.unmount();
    },
  );

  it('keeps local selection isolated across cancel and reopen', async () => {
    const wrapper = mountFilePicker({
      props: { localOnly: true, multiple: true },
    });
    const input = wrapper.get('input[type="file"]');
    const file = new File(['a'], 'secret.zip', { type: 'application/zip' });
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [file],
    });
    await input.trigger('change');
    expect(wrapper.text()).toContain('secret.zip');
    const footer = wrapper.get('[data-testid="modal-footer"]');
    await footer.findAll('button')[0]?.trigger('click');
    expect(wrapper.emitted('localSelect')).toBeUndefined();
    (wrapper.vm as unknown as { open: () => void }).open();
    await nextTick();
    expect(wrapper.text()).not.toContain('secret.zip');
    await input.trigger('change');
    await footer.findAll('button')[1]?.trigger('click');
    expect(wrapper.emitted('localSelect')?.[0]).toEqual([[file]]);
    expect(wrapper.emitted('select')).toBeUndefined();
  });

  it('keeps the multi-select actions outside a long scrolling grid', async () => {
    const files = Array.from({ length: 19 }, (_, index) => ({
      id: index + 1,
      name: `file-${index + 1}.txt`,
      size: 128,
      visibility: 'private' as const,
      status: 'active',
      createdAt: '2026-01-01',
    }));
    coreState.current = createCoreState({
      files: ref(files),
      selectedIds: ref(new Set([1])),
      total: ref(40),
    });

    const wrapper = mountFilePicker({ props: { multiple: true } });
    const header = wrapper.get('[data-testid="modal-header"]');
    const content = wrapper.get('[data-testid="modal-content"]');
    const footer = wrapper.get('[data-testid="modal-footer"]');

    expect(header.classes()).toContain('shrink-0');
    expect(header.classes()).toContain('!pr-20');
    expect(content.classes()).toContain('min-h-0');
    expect(content.classes()).toContain('overflow-y-auto');
    expect(content.element.nextElementSibling).toBe(footer.element);
    expect(content.findAll('[data-xs]')).toHaveLength(19);
    expect(content.find('[title="file-19.txt"]').exists()).toBe(true);
    expect(content.find('[data-testid="pagination"]').exists()).toBe(true);
    expect(content.text()).not.toContain('shared.common.cancel');
    expect(footer.classes()).toContain('justify-between');
    expect(footer.classes()).toContain('shrink-0');
    expect(footer.text()).toContain('shared.filePicker.selectedCount');

    content.element.scrollTop = 500;
    await nextTick();

    expect(content.element.scrollTop).toBe(500);
    expect(content.element.nextElementSibling).toBe(footer.element);
    expect(footer.text()).toContain('shared.common.cancel');
    expect(footer.text()).toContain('shared.filePicker.confirmSelection');

    coreState.current.viewMode.value = 'list';
    await nextTick();
    expect(content.findAll('[data-xs]')).toHaveLength(0);
    expect(content.find('[title="file-19.txt"]').exists()).toBe(true);
    expect(footer.element).toBe(content.element.nextElementSibling);

    const [cancel, confirm] = footer.findAll('button');
    if (!cancel || !confirm) throw new Error('Expected footer actions');
    await cancel.trigger('click');
    await confirm.trigger('click');
    expect(coreState.current.modalApi.close).toHaveBeenCalledOnce();
    expect(coreState.current.handleConfirm).toHaveBeenCalledOnce();
  });

  it('shares selection state and one submit handler between header and footer', async () => {
    const selectedIds = ref(new Set<number>());
    coreState.current = createCoreState({ selectedIds });
    const wrapper = mountFilePicker({ props: { multiple: true } });
    const header = wrapper.get('[data-testid="modal-header"]');
    const footer = wrapper.get('[data-testid="modal-footer"]');
    const topConfirm = header.get('button');
    const bottomConfirm = footer.findAll('button')[1];
    if (!bottomConfirm) throw new Error('Expected footer confirmation');

    expect(topConfirm.attributes('disabled')).toBeDefined();
    expect(
      topConfirm
        .findAll('span')
        .filter((span) =>
          span.text().includes('shared.filePicker.confirmSelection'),
        ),
    ).toHaveLength(1);
    expect(topConfirm.text()).not.toContain('confirmSelectionShort');
    expect(bottomConfirm.attributes('disabled')).toBeDefined();
    expect(header.text()).not.toContain('(2)');
    await topConfirm.trigger('click');
    expect(coreState.current.handleConfirm).not.toHaveBeenCalled();

    selectedIds.value = new Set([1, 2]);
    await nextTick();
    expect(topConfirm.attributes('disabled')).toBeUndefined();
    expect(bottomConfirm.attributes('disabled')).toBeUndefined();
    expect(header.text()).toContain('(2)');
    expect(footer.text()).toContain('shared.filePicker.selectedCount');

    await topConfirm.trigger('click');
    expect(coreState.current.handleConfirm).toHaveBeenCalledOnce();
    await bottomConfirm.trigger('click');
    expect(coreState.current.handleConfirm).toHaveBeenCalledTimes(2);
  });

  it('keeps actions available in an empty multi-select list and selects immediately in single-select mode', async () => {
    const multiple = mountFilePicker({ props: { multiple: true } });
    const footer = multiple.get('[data-testid="modal-footer"]');
    expect(multiple.get('[data-testid="modal-content"]').text()).toContain(
      'shared.filePicker.empty',
    );
    expect(footer.findAll('button')[1]?.attributes('disabled')).toBeDefined();

    const single = mountFilePicker();
    expect(single.find('[data-testid="modal-footer"]').exists()).toBe(false);
    expect(single.find('[data-testid="modal-header"] button').exists()).toBe(
      false,
    );

    const file = {
      id: 1,
      name: 'single.txt',
      size: 128,
      visibility: 'private' as const,
      status: 'active',
      createdAt: '2026-01-01',
    };
    coreState.current.files.value = [file];
    await nextTick();
    await single.get('[title="single.txt"]').trigger('click');
    expect(coreState.current.handleFileClick).toHaveBeenCalledOnce();
    expect(coreState.current.handleFileClick).toHaveBeenCalledWith(file);
    expect(coreState.current.handleConfirm).not.toHaveBeenCalled();
  });

  it('toggles drag overlay visibility from isDragOver', async () => {
    const dragState = ref(true);
    coreState.current = createCoreState({
      isDragOver: dragState,
    });

    const wrapper = mountFilePicker();

    expect(wrapper.text()).toContain('shared.filePicker.releaseToUpload');

    dragState.value = false;
    await nextTick();

    expect(wrapper.text()).not.toContain('shared.filePicker.releaseToUpload');
  });

  it('centers drag overlay text and keeps toolbar search full-width on narrow screens', () => {
    coreState.current = createCoreState({
      isDragOver: ref(true),
    });

    const wrapper = mountFilePicker();
    const overlayTitle = wrapper.find('span.text-center.text-xl');
    const overlayHint = wrapper.find('span.text-center.text-sm');
    const searchInput = wrapper.findComponent({ name: 'InputStub' });
    const toolbar = searchInput.element.parentElement;

    expect(overlayTitle.exists()).toBe(true);
    expect(overlayHint.exists()).toBe(true);
    expect(searchInput.classes()).toContain('w-full');
    expect(searchInput.classes()).toContain('min-w-0');
    expect(toolbar?.className).toContain('flex-wrap');
    expect(toolbar?.className).toContain('sm:flex-nowrap');
  });

  it('uses responsive grid columns for six attachments', () => {
    const files = Array.from({ length: 6 }, (_, index) => ({
      id: index + 1,
      name: `file-${index + 1}.txt`,
      size: 128,
      visibility: 'private' as const,
      status: 'active',
      createdAt: '2026-01-01',
    }));
    coreState.current = createCoreState({
      files: ref(files),
    });

    const wrapper = mountFilePicker();
    const columns = wrapper.findAll('[data-xs]');

    expect(columns).toHaveLength(6);
    expect(
      columns.map((column) => [
        column.attributes('data-xs'),
        column.attributes('data-sm'),
        column.attributes('data-md'),
        column.attributes('data-lg'),
      ]),
    ).toEqual(Array.from({ length: 6 }, () => ['12', '8', '6', '4']));
  });

  it('renders upload queue only when tasks exist', async () => {
    const uploadTasks = ref<UploadTask[]>([
      {
        uid: 'u-1',
        name: 'draft.png',
        file: { type: 'image/png' },
        size: 128,
        percent: 38,
        status: 'uploading',
        visibility: 'private',
      },
    ]);

    coreState.current = createCoreState({
      uploadTasks,
      uploadingCount: ref(1),
    });

    const wrapper = mountFilePicker();

    expect(wrapper.text()).toContain('shared.filePicker.uploadingTitle');
    expect(wrapper.text()).toContain('draft.png');

    uploadTasks.value = [];
    coreState.current.uploadingCount.value = 0;
    await nextTick();

    expect(wrapper.text()).not.toContain('shared.filePicker.uploadingTitle');
  });

  it('shows public intent before enabling the opt-in upload zone', async () => {
    const effectiveUploadVisibility = ref<StorageVisibility>();
    const supportedUploadVisibilities = ref<StorageVisibility[]>(['public']);
    coreState.current = createCoreState({
      effectiveUploadVisibility,
      supportedUploadVisibilities,
    });
    const wrapper = mountFilePicker({
      props: { uploadVisibilityOptions: true },
    });
    const dragger = wrapper.get<HTMLButtonElement>(
      '[data-testid="upload-dragger"]',
    );

    expect(dragger.element.disabled).toBe(true);
    expect(wrapper.text()).toContain('shared.filePicker.visibilityRequired');
    expect(wrapper.text()).toContain(
      'shared.filePicker.publicVisibilityWarning',
    );
    expect(wrapper.get('select').text()).toBe(
      'shared.filePicker.visibilityPublic',
    );

    effectiveUploadVisibility.value = 'public';
    await nextTick();
    expect(dragger.element.disabled).toBe(false);
    expect(wrapper.text()).toContain(
      'shared.filePicker.publicVisibilityWarning',
    );
    expect(wrapper.text()).not.toContain(
      'shared.filePicker.visibilityRequired',
    );

    supportedUploadVisibilities.value = [];
    effectiveUploadVisibility.value = undefined;
    await nextTick();
    expect(dragger.element.disabled).toBe(true);
    expect(wrapper.find('select').exists()).toBe(false);
    expect(wrapper.text()).toContain('shared.filePicker.visibilityUnavailable');
    const retry = wrapper
      .findAll('button')
      .find((button) => button.text() === 'shared.common.retry');
    if (!retry) throw new Error('Expected visibility rules retry');
    await retry.trigger('click');
    expect(coreState.current.loadUploadRules).toHaveBeenCalledOnce();
  });

  it('keeps fixed-visibility callers on the existing upload UI', () => {
    const wrapper = mountFilePicker({ props: { visibility: 'public' } });

    expect(
      wrapper.get<HTMLButtonElement>('[data-testid="upload-dragger"]').element
        .disabled,
    ).toBe(false);
    expect(wrapper.text()).not.toContain('shared.filePicker.visibilityLabel');
    expect(wrapper.text()).not.toContain(
      'shared.filePicker.publicVisibilityWarning',
    );
  });

  it('shows the public-link warning only after choosing public visibility', async () => {
    const selectedUploadVisibility = ref<StorageVisibility>('private');
    coreState.current = createCoreState({
      selectedUploadVisibility,
      snapshotUploadSelection: vi.fn(),
      supportedUploadVisibilities: ref<StorageVisibility[]>([
        'private',
        'public',
      ]),
    });
    const wrapper = mountFilePicker({
      props: { uploadVisibilityOptions: true },
    });

    expect(wrapper.text()).not.toContain(
      'shared.filePicker.publicVisibilityWarning',
    );
    selectedUploadVisibility.value = 'public';
    await nextTick();
    expect(wrapper.text()).toContain(
      'shared.filePicker.publicVisibilityWarning',
    );
  });

  it('enables confirm button when selection exists in multi-select mode', async () => {
    const selectedIds = ref(new Set<number>());
    coreState.current = createCoreState({
      selectedIds,
    });

    const wrapper = mountFilePicker({
      props: {
        multiple: true,
      },
    });

    const getConfirmButton = () =>
      wrapper
        .get('[data-testid="modal-footer"]')
        .findAll('button')
        .find((button) =>
          button.text().includes('shared.filePicker.confirmSelection'),
        );

    const confirmButton = getConfirmButton();
    if (!confirmButton) {
      throw new Error('Confirm button not found');
    }
    expect((confirmButton.element as HTMLButtonElement).disabled).toBe(true);

    selectedIds.value = new Set([1]);
    await nextTick();

    const enabledButton = getConfirmButton();
    if (!enabledButton) {
      throw new Error('Confirm button not found after update');
    }
    expect((enabledButton.element as HTMLButtonElement).disabled).toBe(false);
  });
});
