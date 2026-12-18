import type { Editor, JSONContent } from '@tiptap/core';

/**
 * Switching the parent model is a document boundary. Preserve plugin order,
 * discard the previous undo/redo stack, and start at the new document.
 */
export function replaceEditorDocument(editor: Editor, doc: JSONContent) {
  const plugins = editor.state.plugins;
  const remaining = editor.unregisterPlugin('history');
  if (remaining) {
    const history = plugins.find(
      (plugin) => !remaining.plugins.includes(plugin),
    );
    if (history) editor.registerPlugin(history, () => [...plugins]);
  }
  editor.chain().setMeta('addToHistory', false).setContent(doc).run();
}
