/**
 * 认「一个字」用的。emoji 在 JS 字符串里占两格(甚至更多:❤️ 带变体符、👨‍👩‍👧 是几个人拼起来的),
 * 打字机一格一格走,停在中间就会露出半个字,显示成乱码方块。
 * 老版 Firefox(125 以前)没有 Intl.Segmenter,退回到只认 emoji 的两半
 */
const GRAPHEMES =
  typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter(undefined, { granularity: 'grapheme' })
    : null;

/** 第 n 格要是落在一个字的中间,就挪到这个字的末尾 —— 整个字一起出来,下一格再接着打 */
function wholeCharEnd(text: string, n: number): number {
  if (n <= 0 || n >= text.length) return n;
  if (GRAPHEMES) {
    const seg = GRAPHEMES.segment(text).containing(n);
    return seg && seg.index < n ? seg.index + seg.segment.length : n;
  }
  const prev = text.charCodeAt(n - 1);
  return prev >= 0xd800 && prev <= 0xdbff ? n + 1 : n;
}

/**
 * 逐字显示时把一句话分成两截:已经打出来的(shown)和还没打出来的(rest)。
 * rest 要透明地占着位置(.vn-type-rest),整句一开始就按最后的样子排好 —— 打字时框不长高、字不挪行。
 * skipped(整句直接出)时 rest 是空的
 */
export function typedParts(text: string, n: number, skipped: boolean): { shown: string; rest: string } {
  if (skipped) return { shown: text, rest: '' };
  const cut = wholeCharEnd(text, n);
  return { shown: text.slice(0, cut), rest: text.slice(cut) };
}
