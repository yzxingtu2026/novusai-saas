// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent } from 'vue';

import { describe, expect, it } from 'vitest';

import { useRichTextEditor } from '../useRichTextEditor';

describe('useRichTextEditor updates', () => {
  it('publishes the final character immediately, preserves undo/redo, and destroys on unmount', async () => {
    const updates: string[] = [];
    let api: ReturnType<typeof useRichTextEditor> | undefined;
    const Harness = defineComponent({
      setup() {
        api = useRichTextEditor({
          onUpdate: (_editor, text) => updates.push(text),
        });
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    await flushPromises();
    if (!api?.editor.value) throw new Error('Editor was not created');
    const editor = api.editor.value;

    editor.commands.insertContent('你');
    editor.commands.insertContent('好');
    expect(updates.at(-1)).toBe('你好');
    expect(api.getText()).toBe('你好');

    editor.commands.undo();
    expect(api.getText()).not.toBe('你好');
    editor.commands.redo();
    expect(api.getText()).toBe('你好');

    editor.setEditable(false);
    expect(editor.isEditable).toBe(false);
    editor.setEditable(true);
    expect(editor.isEditable).toBe(true);

    wrapper.unmount();
    expect(editor.isDestroyed).toBe(true);
  });
});
