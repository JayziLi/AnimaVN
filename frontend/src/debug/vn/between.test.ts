import { describe, expect, it } from 'vitest';
import { newBeatCache, parseBeats, type Beat } from '../core/beats';
import type { ChatEntry } from '../lib/chatEntry';
import { buildMacroContext } from '../lib/macros';
import { replyAfter } from './between';
import { vnTagKinds } from './tags';

const KINDS = vnTagKinds('<sprite:{表情}>', '<bg:{场景}>', '<bgm:{音乐}>', '<cg:{CG}>');
const macros = buildMacroContext({ card: null, userName: '旅行者', personaDescription: '', history: [] });

const entry = (id: string, text: string, over: Partial<ChatEntry> = {}): ChatEntry => ({
  id,
  role: 'assistant',
  swipes: [text],
  swipeIndex: 0,
  swipeInfo: [{ sendDate: '' }],
  overswipe: 'regenerate',
  ...over,
});
const user = (id: string, text: string) => entry(id, text, { role: 'user' });

const parse = (entries: ChatEntry[]) =>
  parseBeats({ entries, tagKinds: KINDS, macros, charName: '星绘', userName: '旅行者', cache: newBeatCache() });

const lastAssistant = (beats: Beat[]) => {
  for (let i = beats.length - 1; i >= 0; i--) if (beats[i].parsed) return i;
  return -1;
};

/** a0「你好。」/ 嗨 / a1 = mid / 在吗 / a2「在。」(a2 不给就到 a1 为止) */
function chat(mid: string, o: { tail?: boolean; midOver?: Partial<ChatEntry> } = {}) {
  const entries = [entry('a0', '「你好。」'), user('u1', '嗨'), entry('a1', mid, o.midOver)];
  if (o.tail !== false) entries.push(user('u2', '在吗'), entry('a2', '「在。」'));
  const beats = parse(entries);
  return { beats, last: lastAssistant(beats) };
}

describe('replyAfter:一条回复读完,接着去哪条', () => {
  it('中间那条切不出句子(只写了个立绘标签就停了、整条只有「……」):往下读跳过它,中间玩家说的话照常弹', () => {
    for (const mid of ['<sprite:平静>', '……', '<sprite:平静>\n……']) {
      const { beats, last } = chat(mid);
      expect(beats[2].parsed?.lines).toEqual([]);
      const r = replyAfter(beats, 0, last);
      expect(r.next?.entry.id).toBe('a2');
      expect(r.said).toEqual(['嗨', '在吗']);
    }
  });

  it('切得出句子的照常停在它上面(带引号的「……」是一句台词)', () => {
    const { beats, last } = chat('「……」');
    const r = replyAfter(beats, 0, last);
    expect(r.next?.entry.id).toBe('a1');
    expect(r.said).toEqual(['嗨']);
  });

  it('空的那条是最后一条:还是停在它上面(跳过去就落回前一条,一开口反倒分出新故事线)', () => {
    const { beats, last } = chat('<sprite:平静>', { tail: false });
    expect(replyAfter(beats, 0, last).next?.entry.id).toBe('a1');
  });

  it('正在写、还没写出第一句的不跳:翻历史时要能跟到新回复上', () => {
    const { beats, last } = chat('<sprite:平静>', { tail: false, midOver: { streaming: true } });
    expect(replyAfter(beats, 0, last).next?.entry.id).toBe('a1');
  });

  it('已经是最新一条:没有下一条,后面的玩家话也不弹', () => {
    const { beats, last } = chat('「好。」');
    expect(replyAfter(beats, 4, last)).toEqual({ said: [], next: null });
  });
});
