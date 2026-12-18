// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { defineComponent } from 'vue';

import { Extension } from '@tiptap/core';
import { Plugin } from '@tiptap/pm/state';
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

  it('syncs text and revision when a ProseMirror plugin appends a document transaction', async () => {
    const updates: string[] = [];
    let api: ReturnType<typeof useRichTextEditor> | undefined;
    const appendBang = Extension.create({
      name: 'appendBang',
      addProseMirrorPlugins() {
        return [
          new Plugin({
            appendTransaction: (_transactions, _oldState, newState) => {
              if (newState.doc.textContent.endsWith('!')) return null;
              return newState.tr.insertText('!');
            },
          }),
        ];
      },
    });
    const Harness = defineComponent({
      setup() {
        api = useRichTextEditor({
          extensions: [appendBang],
          onUpdate: (_json, text) => updates.push(text),
        });
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    await flushPromises();
    if (!api?.editor.value) throw new Error('Editor was not created');

    const revisionBefore = api.getRevision();
    api.editor.value.commands.insertContent('a');

    expect(api.getText()).toBe('a!');
    expect(updates.at(-1)).toBe('a!');
    expect(api.getRevision()).toBeGreaterThan(revisionBefore);
    wrapper.unmount();
  });

  it('keeps the exported composable onUpdate JSON, text, and word count signature', async () => {
    const updates: unknown[][] = [];
    let api: ReturnType<typeof useRichTextEditor> | undefined;
    const Harness = defineComponent({
      setup() {
        api = useRichTextEditor({
          onUpdate: (...args) => updates.push(args),
        });
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    await flushPromises();
    if (!api?.editor.value) throw new Error('Editor was not created');

    api.editor.value.commands.insertContent('hello');

    expect(updates.at(-1)?.[0]).toEqual(api.getJSON());
    expect(updates.at(-1)?.[1]).toBe('hello');
    expect(updates.at(-1)?.[2]).toBe(1);
    wrapper.unmount();
  });
});
