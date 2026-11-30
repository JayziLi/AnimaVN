import { describe, expect, it } from 'vitest';
import type { CardSceneParts } from '../../lib/api';
import type { CardBindingWriter } from '../libraryApi';
import type { LibraryItem } from '../libraryModel';
import { packGroups, usedMessage, giveTo, usingLine } from './phoneAssetsModel';

const item = (id: string, name: string, count: number, cardIds: string[] = []): LibraryItem => ({
  id,
  name,
  count,
  bytes: 0,
  card_ids: cardIds,
  cover_sha: null,
  content_key: null,
  import_job_id: null,
  created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z',
});

/** 记下每次写了什么的假 writer(不碰网络) */
function recordingWriter() {
  const calls: unknown[][] = [];
  const writer: CardBindingWriter = {
    sprite: async (...a) => void calls.push(['sprite', ...a]),
    scene: async (...a) => void calls.push(['scene', ...a]),
    cg: async (...a) => void calls.push(['cg', ...a]),
    voice: async (...a) => void calls.push(['voice', ...a]),
  };
  return { writer, calls };
}

describe('usingLine: the small line under each row of the phone assets page', () => {
  it('names the pack she uses and how many pictures or tracks it has', () => {
    expect(usingLine('sprite', [item('a', '鲸鱼娘 · 女仆（GPT）', 12, ['c1'])], 'c1')).toBe('鲸鱼娘 · 女仆（GPT） · 12 张');
    expect(usingLine('bgm', [item('m', '千年', 10, ['c1'])], 'c1')).toBe('千年 · 10 首');
  });

  it('says 不用 when nothing of that kind is on her card', () => {
    expect(usingLine('cg', [item('x', '别的卡的 CG', 4, ['c2'])], 'c1')).toBe('不用');
  });

  it('lists the names when more than one is on her card', () => {
    expect(usingLine('bg', [item('a', '千年', 18, ['c1']), item('b', '校园', 11, ['c1'])], 'c1')).toBe('千年、校园');
  });
});

describe('packGroups: the pack list puts what she uses first', () => {
  it('splits into in use and the rest, the rest sorted by name', () => {
    const list = [item('b', 'B 包', 1), item('u', '在用的', 1, ['c1']), item('a', 'A 包', 1)];
    const g = packGroups(list, 'c1');
    expect(g.using.map((i) => i.id)).toEqual(['u']);
    expect(g.others.map((i) => i.id)).toEqual(['a', 'b']);
  });
});

describe('giveTo: putting a pack on her card', () => {
  const scene: CardSceneParts = { bg: ['old-bg'], bgm: ['old-bgm'] };
  const readScene = async () => scene;
  // 她现在绑着导入的 CG 包 A 和生图收藏建的 AI 包 G
  const readCg = async () => ['A', 'G'];
  const cgPacks = [
    { id: 'A', generated: false },
    { id: 'B', generated: false },
    { id: 'G', generated: true },
  ];

  it('replaces the whole sprite set', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'sprite', 'c1', 'p1', readScene, readCg, cgPacks);
    expect(calls).toEqual([['sprite', 'c1', ['p1']]]);
  });

  it('changes only the background side and keeps her music', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'bg', 'c1', 'p2', readScene, readCg, cgPacks);
    expect(calls).toEqual([['scene', 'c1', { bg: ['p2'], bgm: ['old-bgm'] }]]);
  });

  it('changes only the music side and keeps her backgrounds', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'bgm', 'c1', 'p3', readScene, readCg, cgPacks);
    expect(calls).toEqual([['scene', 'c1', { bg: ['old-bg'], bgm: ['p3'] }]]);
  });

  it('turns CG off when no pack is given', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'cg', 'c1', null, readScene, readCg, cgPacks);
    expect(calls).toEqual([['cg', 'c1', []]]);
  });

  it('换一个导入的 CG 包:原来导入的换掉,生图收藏的 AI 包留着', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'cg', 'c1', 'B', readScene, readCg, cgPacks);
    expect(calls).toEqual([['cg', 'c1', ['B', 'G']]]);
  });

  it('给她用的是 AI 包:导入的包不拿掉', async () => {
    const { writer, calls } = recordingWriter();
    await giveTo(writer, 'cg', 'c1', 'G', readScene, async () => ['A'], cgPacks);
    expect(calls).toEqual([['cg', 'c1', ['G', 'A']]]);
  });
});

describe('usedMessage: the note after a change', () => {
  it('says which pack she uses now', () => {
    expect(usedMessage('DeepSeek娘', 'Claude娘')).toBe('「DeepSeek娘」现在用「Claude娘」了');
  });
  it('says CG is off', () => {
    expect(usedMessage('DeepSeek娘', null)).toBe('「DeepSeek娘」不用 CG 了');
  });
});
