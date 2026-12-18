import type { Editor } from '@tiptap/core';

import type { WatchSource } from 'vue';

import { shallowRef, watch } from 'vue';

const formats = [
  'bold',
  'italic',
  'underline',
  'strike',
  'code',
  'highlight',
  'bulletList',
  'orderedList',
  'taskList',
  'blockquote',
  'codeBlock',
  'link',
  'subscript',
  'superscript',
] as const;
const compactFormats = [
  'bold',
  'italic',
  'underline',
  'strike',
  'bulletList',
  'orderedList',
] as const;

function formatKey(
  name: Record<string, unknown> | string,
  attrs?: Record<string, unknown>,
) {
  return `${JSON.stringify(name)}:${JSON.stringify(attrs)}`;
}

export function useToolbarState(
  editorSource: WatchSource<Editor | undefined>,
  options: { compact?: boolean; history?: boolean } = {},
) {
  const active = shallowRef(new Set<string>());
  const undo = shallowRef(false);
  const redo = shallowRef(false);

  watch(
    editorSource,
    (editor, _, onCleanup) => {
      if (!editor) return;

      const update = () => {
        const next = new Set<string>();
        for (const name of options.compact ? compactFormats : formats) {
          if (editor.isActive(name)) next.add(formatKey(name));
        }
        for (const level of options.compact ? [2, 3] : [1, 2, 3]) {
          const attrs = { level };
          if (editor.isActive('heading', attrs))
            next.add(formatKey('heading', attrs));
        }
        if (!options.compact) {
          for (const textAlign of ['left', 'center', 'right']) {
            const attrs = { textAlign };
            if (editor.isActive(attrs)) next.add(formatKey(attrs));
          }
        }
        const previous = active.value;
        if (
          previous.size !== next.size ||
          [...next].some((key) => !previous.has(key))
        ) {
          active.value = next;
        }
        if (options.history) {
          undo.value = editor.can().undo();
          redo.value = editor.can().redo();
        }
      };

      editor.on('transaction', update);
      update();
      onCleanup(() => editor.off('transaction', update));
    },
    { immediate: true },
  );

  return {
    canRedo: redo,
    canUndo: undo,
    isActive: (
      name: Record<string, unknown> | string,
      attrs?: Record<string, unknown>,
    ) => active.value.has(formatKey(name, attrs)),
  };
}
