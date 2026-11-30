import { afterEach, describe, expect, it, vi } from 'vitest';
import { typedParts } from './typedParts';

describe('typedParts', () => {
  it('splits at the typed count', () => {
    expect(typedParts('abcdef', 2, false)).toEqual({ shown: 'ab', rest: 'cdef' });
  });
  it('nothing typed yet: the whole line is rest', () => {
    expect(typedParts('abc', 0, false)).toEqual({ shown: '', rest: 'abc' });
  });
  it('all typed: rest is empty', () => {
    expect(typedParts('abc', 3, false)).toEqual({ shown: 'abc', rest: '' });
  });
  it('skipped shows the whole line at once', () => {
    expect(typedParts('abc', 0, true)).toEqual({ shown: 'abc', rest: '' });
  });
});

/** 每一格切出来的两截:拼回去还是原句,而且哪一截都不能以落单的半个 emoji 开头或结尾 */
function expectWholeChars(text: string) {
  for (let n = 0; n <= text.length; n++) {
    const { shown, rest } = typedParts(text, n, false);
    expect(shown + rest).toBe(text);
    expect(shown.length).toBeGreaterThanOrEqual(n);
    expect(/[\uD800-\uDBFF]$/.test(shown), `第 ${n} 格 shown 末尾是半个字`).toBe(false);
    expect(/^[\uDC00-\uDFFF]/.test(rest), `第 ${n} 格 rest 开头是半个字`).toBe(false);
  }
}

describe('打字机只在完整的字中间切', () => {
  it('emoji 占两格:打到它的前一半时整个 emoji 一起出来', () => {
    expect(typedParts('啊😀哦', 2, false)).toEqual({ shown: '啊😀', rest: '哦' });
    expect(typedParts('啊😀哦', 1, false)).toEqual({ shown: '啊', rest: '😀哦' });
    expect(typedParts('啊😀哦', 3, false)).toEqual({ shown: '啊😀', rest: '哦' });
  });

  it('每一格都不露出半个 emoji', () => {
    expectWholeChars('今天🎵好开心😆!🍰🍰');
  });

  it('带变体符的 ❤️、几个人拼成的 👨‍👩‍👧 也不拆开', () => {
    expect(typedParts('好❤️呀', 2, false)).toEqual({ shown: '好❤️', rest: '呀' });
    const family = '👨‍👩‍👧';
    for (let n = 2; n < 1 + family.length; n++) {
      expect(typedParts(`a${family}b`, n, false).shown).toBe(`a${family}`);
    }
  });

  it('普通的中文、日文、换行照旧一格一个字', () => {
    const text = '「おはよう」\n早上好。';
    for (let n = 0; n <= text.length; n++) {
      expect(typedParts(text, n, false).shown).toBe(text.slice(0, n));
    }
  });

  describe('浏览器没有 Intl.Segmenter(老版 Firefox)', () => {
    afterEach(() => {
      vi.unstubAllGlobals();
      vi.resetModules();
    });

    it('退回到只看 emoji 的两半,照样不露出半个字', async () => {
      vi.stubGlobal('Intl', Object.create(Intl, { Segmenter: { value: undefined } }));
      vi.resetModules();
      const { typedParts: fallback } = await import('./typedParts');
      expect(fallback('啊😀哦', 2, false)).toEqual({ shown: '啊😀', rest: '哦' });
      expect(fallback('啊😀哦', 1, false)).toEqual({ shown: '啊', rest: '😀哦' });
      expect(fallback('abc', 2, false)).toEqual({ shown: 'ab', rest: 'c' });
    });
  });
});
