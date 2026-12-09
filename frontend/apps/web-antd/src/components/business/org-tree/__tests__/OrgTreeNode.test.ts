// @vitest-environment happy-dom
import type { OrgTreeNodeData } from '../types';

import { mount } from '@vue/test-utils';

import { describe, expect, it, vi } from 'vitest';

import OrgTreeNode from '../OrgTreeNode.vue';

const leader = { id: 7, username: '负责人甲', fullName: '负责人甲' };

function createNode(overrides: Partial<OrgTreeNodeData> = {}): OrgTreeNodeData {
  return {
    id: 1,
    code: 'engineering',
    name: '研发部',
    type: 'department',
    isActive: true,
    sortOrder: 0,
    level: 0,
    hasChildren: false,
    allowMembers: true,
    memberCount: 12,
    permissionsCount: 3,
    leader,
    createdAt: '2026-01-01T00:00:00Z',
    children: [],
    ...overrides,
  };
}

describe('orgTreeNode', () => {
  it('hides leaders on root and recursive nodes while retaining node data and counts', async () => {
    const root = createNode({
      children: [
        createNode({
          id: 2,
          code: 'platform',
          name: '平台组',
          level: 1,
        }),
      ],
      hasChildren: true,
    });
    const onSelect = vi.fn();
    const onEdit = vi.fn();
    const wrapper = mount(OrgTreeNode, {
      props: {
        expandedIds: new Set([root.id]),
        isExpanded: (id: number) => id === root.id,
        level: 0,
        node: root,
        onSelect,
        onEdit,
      },
      global: {
        stubs: {
          Button: {
            template: '<button><slot /></button>',
          },
          IconifyIcon: true,
          Spin: true,
          Tag: { template: '<span><slot /></span>' },
          Tooltip: {
            inheritAttrs: false,
            template: '<span><slot /></span>',
          },
        },
      },
    });

    expect(wrapper.text()).toContain('12');
    expect(wrapper.text()).toContain('3');
    expect(wrapper.text()).not.toContain(leader.username);
    expect(wrapper.find('[icon="lucide:crown"]').exists()).toBe(false);

    await wrapper.find('.org-tree-node > .group').trigger('click');
    expect(onSelect).toHaveBeenCalledWith(root);

    await wrapper
      .find('.org-tree-node > .group')
      .findAll('button')
      .at(-2)
      ?.trigger('click');
    expect(onEdit).toHaveBeenCalledWith(root);

    const child = wrapper.findAll('.org-tree-node').at(1);
    expect(child?.text()).toContain('平台组');
    expect(child?.text()).not.toContain(leader.username);
    expect(child?.find('[icon="lucide:crown"]').exists()).toBe(false);
  });
});
