import { describe, expect, it } from 'vitest';
import { followReply } from './followReply';

const reply = (id: string, swipeIndex = 0) => ({ id, role: 'assistant' as const, swipeIndex });
const said = (id: string) => ({ id, role: 'user' as const, swipeIndex: 0 });

describe('followReply', () => {
  it('发送:最后多了一条没见过的回复,跳到它的第一句', () => {
    const seen = new Set(['a1', 'u1', 'a2']);
    const entries = [reply('a1'), said('u1'), reply('a2'), said('u2'), reply('a3')];
    expect(followReply(entries, seen, { id: 'a2', swipe: 0, line: 12 })).toEqual({ id: 'a3', swipe: 0, line: 0 });
  });

  it('插话:读到一半开口,那条截成新分支 —— 直接跳到新回复,不先停在截断那条上', () => {
    // 光标还记着 a2 的旧分支 0;截断后 a2 换到分支 1,后面接玩家这句和正在写的新回复
    const seen = new Set(['a1', 'u1', 'a2']);
    const entries = [reply('a1'), said('u1'), reply('a2', 1), said('u2'), reply('a3')];
    expect(followReply(entries, seen, { id: 'a2', swipe: 0, line: 7 })).toEqual({ id: 'a3', swipe: 0, line: 0 });
  });

  it('已经跟过去了:不再挪(渲染时调,挪完下一遍要停)', () => {
    const seen = new Set(['a1']);
    expect(followReply([reply('a1'), said('u1'), reply('a2')], seen, { id: 'a2', swipe: 0, line: 0 })).toBeNull();
  });

  it('删掉最后一条后露出来的旧回复是见过的,不跳', () => {
    const seen = new Set(['a1', 'u1', 'a2', 'u2', 'a3']);
    expect(followReply([reply('a1'), said('u1'), reply('a2')], seen, { id: 'a1', swipe: 0, line: 3 })).toBeNull();
  });

  it('最后一条是玩家说的(生成失败、回复撤掉了):不跳', () => {
    const seen = new Set(['a1']);
    expect(followReply([reply('a1'), said('u1')], seen, { id: 'a1', swipe: 0, line: 3 })).toBeNull();
  });

  it('还没有光标(空对话里第一条回复)也跳', () => {
    expect(followReply([reply('a1')], new Set(), null)).toEqual({ id: 'a1', swipe: 0, line: 0 });
  });
});
