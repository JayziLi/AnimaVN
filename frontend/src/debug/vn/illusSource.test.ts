import { describe, expect, it } from 'vitest';
import type { Beat } from '../core/beats';
import { illusSource } from './illusSource';

/** n 句的回复;n 是 null = 玩家说的话 */
const beat = (id: string, n: number | null): Beat =>
  ({
    entry: { id },
    parsed: n === null ? null : { lines: Array.from({ length: n }, (_, i) => ({ text: `${id}-${i}` })) },
    raw: '',
  }) as unknown as Beat;

const at = (beats: Beat[], index: number, line: number) => {
  const s = illusSource(beats, index, line);
  return s && { id: s.entry.id, line: s.line };
};

describe('illusSource', () => {
  it('平时:就看光标这条这句', () => {
    const beats = [beat('a1', 8), beat('u1', null), beat('a2', 5)];
    expect(at(beats, 2, 3)).toEqual({ id: 'a2', line: 3 });
  });

  it('等回复(新回复一句都还没有):接着显示上一条回复最后一句的图', () => {
    // 插话时上一条已经截到玩家读到的那句,它的最后一句就是开口那一刻停的地方
    const beats = [beat('a1', 51), beat('u1', null), beat('a2', 0)];
    expect(at(beats, 2, 0)).toEqual({ id: 'a1', line: 50 });
  });

  it('新回复一出字就看它自己的(第一句没图,上一张就收起)', () => {
    const beats = [beat('a1', 51), beat('u1', null), beat('a2', 1)];
    expect(at(beats, 2, 0)).toEqual({ id: 'a2', line: 0 });
  });

  it('前面没有带句子的回复:没有', () => {
    expect(at([beat('a1', 0)], 0, 0)).toBeNull();
    expect(at([beat('u1', null), beat('a1', 0)], 1, 0)).toBeNull();
  });

  it('光标不在任何回复上:没有', () => {
    expect(at([beat('a1', 3)], -1, 0)).toBeNull();
  });
});
