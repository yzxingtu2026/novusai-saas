// @vitest-environment happy-dom
import type { PermissionNode } from '../types';

import { mount } from '@vue/test-utils';
import { Tree } from 'ant-design-vue';
import { nextTick } from 'vue';
import { describe, expect, it, vi } from 'vitest';

import PermissionSelector from '../PermissionSelector.vue';

vi.mock('#/locales', () => ({
  $t: (key: string, values?: { selected: number; total: number }) =>
    values ? `${values.selected}/${values.total}` : key,
}));
vi.mock('@vben/icons', () => ({ IconifyIcon: 'span' }));
vi.mock('ant-design-vue', async () => {
  const { defineComponent, h } = await import('vue');
  const Content = defineComponent({
    setup:
      (_, { slots }) =>
      () =>
        h('div', slots.default?.()),
  });
  return {
    Button: defineComponent({
      setup:
        (_, { attrs, slots }) =>
        () =>
          h('button', attrs, slots.default?.()),
    }),
    Empty: Content,
    Spin: Content,
    Tag: Content,
    Tooltip: Content,
    Tree: defineComponent({
      props: ['checkedKeys', 'checkStrictly', 'treeData'],
      emits: ['check', 'expand'],
      setup: () => () => h('div'),
    }),
  };
});

const permissions: PermissionNode[] = [
  {
    children: [
      {
        code: 'op:2',
        id: 2,
        name: 'Direct operation',
        parentId: 1,
        sortOrder: 1,
        type: 'operation',
      },
      {
        code: 'menu:3',
        id: 3,
        name: 'Nested menu',
        parentId: 1,
        sortOrder: 2,
        type: 'menu',
      },
    ],
    code: 'menu:1',
    id: 1,
    name: 'Root menu',
    parentId: null,
    sortOrder: 1,
    type: 'menu',
  },
];

describe('plan permission selector', () => {
  it('shows inherited operations while emitting only explicit saved IDs', async () => {
    const wrapper = mount(PermissionSelector, {
      props: { inheritMenuOperations: true, modelValue: [1], permissions },
    });
    const tree = wrapper.getComponent(Tree);
    expect(tree.props('checkStrictly')).toBe(true);
    expect(tree.props('checkedKeys')).toEqual({
      checked: [1, 2],
      halfChecked: [],
    });
    expect(tree.props('treeData')?.[0]?.children?.[0]).toMatchObject({
      disabled: true,
      isMenuGranted: true,
      type: 'operation',
    });
    expect(wrapper.text()).toContain('2/3');
    expect(wrapper.get('[role="checkbox"]').attributes('aria-checked')).toBe(
      'mixed',
    );

    await wrapper.get('[role="checkbox"]').trigger('click');
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([[1, 3]]);
    expect(wrapper.get('[role="checkbox"]').attributes('aria-checked')).toBe(
      'true',
    );
    wrapper.unmount();
  });

  it('keeps a child explicit until its parent menu is selected', async () => {
    const wrapper = mount(PermissionSelector, {
      props: { inheritMenuOperations: true, modelValue: [2], permissions },
    });
    const tree = wrapper.getComponent(Tree);
    expect(tree.props('checkedKeys')).toEqual({
      checked: [2],
      halfChecked: [1],
    });
    tree.vm.$emit('check', { checked: [2, 1], halfChecked: [] }, {});
    await nextTick();
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([[1]]);
    expect(tree.props('checkedKeys')).toEqual({
      checked: [1, 2],
      halfChecked: [],
    });
    wrapper.unmount();
  });
});
