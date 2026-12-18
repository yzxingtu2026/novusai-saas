// @vitest-environment happy-dom
import type { Editor } from '@tiptap/core';

import { mount } from '@vue/test-utils';
import { defineComponent, nextTick } from 'vue';

import { describe, expect, it, vi } from 'vitest';

import { useToolbarState } from '../useToolbarState';

describe('toolbar state', () => {
  it('tracks selection and history transactions and removes its listener on unmount', async () => {
    let transaction: () => void = () => {};
    let bold = false;
    let undo = false;
    const editor = {
      isActive: vi.fn((name: string) => name === 'bold' && bold),
      can: () => ({ undo: () => undo, redo: () => false }),
      on: vi.fn((_event: string, listener: () => void) => {
        transaction = listener;
      }),
      off: vi.fn(),
    } as unknown as Editor;
    let toolbar: ReturnType<typeof useToolbarState> | undefined;
    const Harness = defineComponent({
      setup() {
        toolbar = useToolbarState(() => editor, { history: true });
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    if (!toolbar) throw new Error('Toolbar was not created');
    expect(toolbar.isActive('bold')).toBe(false);
    expect(toolbar.canUndo.value).toBe(false);

    bold = true;
    undo = true;
    transaction();
    await nextTick();
    expect(toolbar.isActive('bold')).toBe(true);
    expect(toolbar.canUndo.value).toBe(true);

    wrapper.unmount();
    expect(editor.off).toHaveBeenCalledWith('transaction', transaction);
  });
});
