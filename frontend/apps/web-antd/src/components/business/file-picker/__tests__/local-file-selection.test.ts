import { describe, expect, it } from 'vitest';

// @vitest-environment happy-dom
import { resolveAcceptMimeFilter } from '../file-picker-contracts';
import { selectLocalFiles } from '../local-file-selection';

const options = {
  accept: '.zip,application/json',
  imageOnly: false,
  maxCount: 2,
  maxFileSize: 10,
  multiple: true,
  translate: (key: string) => key,
};

describe('local file selection', () => {
  it('keeps original File objects and rejects excess, oversized and wrong types', () => {
    const zip = new File(['a'], 'plugin.zip');
    const json = new File(['b'], 'schema.json', { type: 'application/json' });
    const excess = new File(['c'], 'other.zip');
    const oversized = new File(['too big'], 'huge.zip');
    Object.defineProperty(oversized, 'size', { value: 11 });
    const wrong = new File(['x'], 'private.pem');
    const result = selectLocalFiles(
      [],
      [zip, json, excess, oversized, wrong],
      options,
    );
    expect(result.files).toEqual([zip, json]);
    expect(result.files[0]).toBe(zip);
    expect(result.rejected).toHaveLength(3);
  });

  it('replaces single selection and allows the same file after cancel', () => {
    const first = new File(['a'], 'first.zip');
    const again = new File(['a'], 'first.zip');
    expect(
      selectLocalFiles([first], [again], { ...options, multiple: false }).files,
    ).toEqual([again]);
    expect(selectLocalFiles([], [again], options).files).toEqual([again]);
  });
});

it('keeps source files visible alongside images in mixed pickers', () => {
  expect(resolveAcceptMimeFilter('image/*,.psd,.ai')).toBe('');
  expect(resolveAcceptMimeFilter('image/*')).toBe('image');
});
