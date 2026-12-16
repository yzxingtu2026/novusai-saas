// @vitest-environment happy-dom
// Test type: behavioral. Actual selector and Ant Tree.
import type { PermissionNode } from '../types';

import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';

import { Input, Tree } from 'ant-design-vue';
import { afterEach, describe, expect, it, vi } from 'vitest';

import PermissionSelector from '../PermissionSelector.vue';

vi.mock('#/locales', () => ({
  $t: (key: string, values?: { selected: number; total: number }) =>
    values ? `${values.selected}/${values.total}` : key,
}));
vi.mock('@vben/icons', () => ({
  IconifyIcon: defineComponent({
    props: { icon: { default: '', type: String } },
    setup: (props) => () => h('i', { 'data-icon': props.icon }),
  }),
}));

enableAutoUnmount(afterEach);
const permissions: PermissionNode[] = [
  {
    children: [
      {
        code: 'operation:2',
        id: 2,
        name: 'Configure',
        parentId: 1,
        sortOrder: 2,
        type: 'operation',
      },
      {
        code: 'menu:3',
        id: 3,
        name: 'Nested menu',
        parentId: 1,
        sortOrder: 3,
        type: 'menu',
      },
    ],
    code: 'menu:1',
    id: 1,
    name: 'WeCom login',
    parentId: null,
    sortOrder: 1,
    type: 'menu',
  },
];

function render(modelValue: number[]) {
  return mount(PermissionSelector, {
    props: {
      defaultExpandedLevel: 1,
      inheritMenuOperations: true,
      modelValue,
      permissions,
    },
  });
}

function row(wrapper: ReturnType<typeof render>, label: string) {
  const result = wrapper
    .findAll('.ant-tree-treenode')
    .find(
      (node) =>
        node.find('.permission-node__title').exists() &&
        node.find('.permission-node__title').text() === label,
    );
  if (!result) throw new Error(`Missing permission ${label}`);
  return result;
}

describe('plan permission selector', () => {
  it('excludes unavailable catalog nodes from selection and counts while retaining their hierarchy', async () => {
    const wrapper = render([]);
    await wrapper.setProps({ disabledPermissionIds: [1, 3] });
    expect(
      row(wrapper, 'WeCom login').get('.ant-tree-checkbox').classes(),
    ).toContain('ant-tree-checkbox-disabled');
    expect(row(wrapper, 'Configure').exists()).toBe(true);
    expect(wrapper.text()).toContain('0/1');
    (wrapper.vm as unknown as { selectAll: () => void }).selectAll();
    await flushPromises();
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toEqual([2]);
    expect(wrapper.text()).toContain('1/1');

    wrapper.getComponent(Input).vm.$emit('update:value', 'operation:2');
    await flushPromises();
    expect(wrapper.getComponent(Input).props('value')).toBe('operation:2');
    expect(
      (
        wrapper.getComponent(Tree).props('treeData') as Array<{
          children: unknown[];
        }>
      )[0]?.children,
    ).toHaveLength(1);
    expect(row(wrapper, 'WeCom login').exists()).toBe(true);
    expect(row(wrapper, 'Configure').exists()).toBe(true);
    expect(
      wrapper.findAll('.permission-node__title').map((node) => node.text()),
    ).toEqual(['WeCom login', 'Configure']);
    wrapper.getComponent(Input).vm.$emit('update:value', 'Nested');
    await flushPromises();
    expect(
      wrapper.findAll('.permission-node__title').map((node) => node.text()),
    ).toEqual(['WeCom login', 'Nested menu']);
  });

  it('shows inherited operations checked and read-only and marks a partially selected branch', () => {
    const wrapper = render([1]);
    const operation = row(wrapper, 'Configure').get('.ant-tree-checkbox');
    expect(operation.classes()).toContain('ant-tree-checkbox-checked');
    expect(operation.classes()).toContain('ant-tree-checkbox-disabled');
    expect(row(wrapper, 'Configure').text()).toContain(
      'component.permissionSelector.grantedByMenu',
    );
    expect(row(wrapper, 'WeCom login').text()).toContain(
      'component.permissionSelector.partialBranch',
    );
    expect(wrapper.text()).toContain('2/3');
    expect(
      wrapper.get('input.ant-checkbox-input').attributes('aria-checked'),
    ).toBe('mixed');
    expect(wrapper.emitted('update:modelValue')).toBeUndefined();
  });

  it('keeps a historical explicit operation when its menu is deselected', async () => {
    const wrapper = render([1, 2]);
    expect(
      row(wrapper, 'Configure').get('.ant-tree-checkbox').classes(),
    ).not.toContain('ant-tree-checkbox-disabled');
    await row(wrapper, 'WeCom login')
      .get('.ant-tree-checkbox')
      .trigger('click');
    await flushPromises();
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([[2]]);
    expect(
      row(wrapper, 'Configure').get('.ant-tree-checkbox').classes(),
    ).toContain('ant-tree-checkbox-checked');
  });

  it('shows all effective grants after select-all and keeps the existing direct child grant', async () => {
    const wrapper = render([2]);
    await wrapper.get('input.ant-checkbox-input').setValue(true);
    await flushPromises();
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toEqual([
      2, 1, 3,
    ]);
    expect(wrapper.text()).toContain('3/3');
    expect(
      wrapper.get<HTMLInputElement>('input.ant-checkbox-input').element.checked,
    ).toBe(true);
    await wrapper.get('input.ant-checkbox-input').setValue(false);
    await flushPromises();
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([[]]);
  });

  it('keeps newly inherited IDs outside the select-all payload', async () => {
    const wrapper = render([]);
    await wrapper.get('input.ant-checkbox-input').setValue(true);
    await flushPromises();
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([[1, 3]]);
    expect(wrapper.text()).toContain('3/3');
  });
});
