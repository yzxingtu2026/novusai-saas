// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent } from 'vue';

import { expect, it } from 'vitest';

import { replaceEditorDocument } from '../replaceEditorDocument';
import { useRichTextEditor } from '../useRichTextEditor';

it('isolates undo and redo when the same editor switches documents', async () => {
  let api: ReturnType<typeof useRichTextEditor> | undefined;
  const wrapper = mount(
    defineComponent({
      setup() {
        api = useRichTextEditor();
        return () => null;
      },
    }),
  );
  try {
    await flushPromises();
    const editor = api?.editor.value;
    if (!editor) throw new Error('Editor was not created');
    editor.commands.insertContent('上一份');
    const plugins = editor.state.plugins;
    replaceEditorDocument(editor, {
      type: 'doc',
      content: [
        { type: 'paragraph', content: [{ type: 'text', text: '另一份稿' }] },
      ],
    });
    expect(editor.state.plugins).toEqual(plugins);
    expect(editor.can().undo()).toBe(false);
    editor.commands.insertContent('改');
    const edited = editor.getText();
    expect(edited).toContain('改');
    expect(editor.commands.undo()).toBe(true);
    expect(editor.getText()).toBe('另一份稿');
    expect(editor.commands.undo()).toBe(false);
    expect(editor.commands.redo()).toBe(true);
    expect(editor.getText()).toBe(edited);
  } finally {
    wrapper.unmount();
  }
});
