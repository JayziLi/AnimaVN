import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { focusSaver } from './sceneEdit';

/** 假的写库:每次调用记下来,手动决定什么时候回来;回来时把值记进假库 */
function fakeSend() {
  const db: Record<string, number> = {};
  const calls: { id: string; x: number; done: () => void }[] = [];
  const send = vi.fn(
    (id: string, x: number) =>
      new Promise<void>((resolve) => {
        calls.push({
          id,
          x,
          done: () => {
            db[id] = x;
            resolve();
          },
        });
      }),
  );
  return { calls, send, db };
}

/** 让 .finally 里的回调跑完 */
const settle = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
};

describe('focusSaver(背景竖屏焦点停手再写库)', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('连按五下方向键:停手 400ms 才写一次,写的是最后按到的那个值', () => {
    const { calls, send } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    for (const x of [51, 52, 53, 54, 55]) {
      expect(saver.set('bg1', x, 50)).toBe(true);
      vi.advanceTimersByTime(100);
    }
    expect(send).not.toHaveBeenCalled();
    vi.advanceTimersByTime(300);
    expect(calls.map((c) => [c.id, c.x])).toEqual([['bg1', 55]]);
  });

  it('和库里一样、也没有没写完的:不用存,告诉外面直接清草稿', () => {
    const { send } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    expect(saver.set('bg1', 50, 50)).toBe(false);
    expect(saver.busy('bg1')).toBe(false);
    vi.advanceTimersByTime(1000);
    expect(send).not.toHaveBeenCalled();
  });

  it('先 → 再 ←,51 还没写就按回库里的 50:照样写 50,不会让排着的 51 写进去', () => {
    const { calls, send } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    saver.set('bg1', 51, 50);
    vi.advanceTimersByTime(50);
    expect(saver.set('bg1', 50, 50)).toBe(true);
    vi.advanceTimersByTime(400);
    expect(calls.map((c) => c.x)).toEqual([50]);
  });

  it('51 已经在路上又按回库里的 50:等 51 回来接着写 50,库里最后是 50 不是 51', async () => {
    const { calls, send, db } = fakeSend();
    const onSettled = vi.fn();
    const saver = focusSaver({ send, onSettled });
    saver.set('bg1', 51, 50);
    vi.advanceTimersByTime(400);
    expect(calls.map((c) => c.x)).toEqual([51]);
    // 库里那时还是 50,但 51 马上就要写进去了:不能当成「没变」不存
    expect(saver.set('bg1', 50, 50)).toBe(true);
    vi.advanceTimersByTime(400);
    calls[0].done();
    await settle();
    expect(onSettled).not.toHaveBeenCalled();
    expect(calls.map((c) => c.x)).toEqual([51, 50]);
    calls[1].done();
    await settle();
    expect(db.bg1).toBe(50);
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledWith('bg1', 50);
  });

  it('上一次还没存完又按了:等它回来再写下一次,两次都回来了才告诉外面可以清掉草稿', async () => {
    const { calls, send } = fakeSend();
    const onSettled = vi.fn();
    const saver = focusSaver({ send, onSettled });
    saver.set('bg1', 51, 50);
    vi.advanceTimersByTime(400);
    expect(calls.map((c) => c.x)).toEqual([51]);
    // 51 还在路上,又按到了 53
    saver.set('bg1', 52, 50);
    saver.set('bg1', 53, 50);
    vi.advanceTimersByTime(400);
    // 同一时间只有一个请求在路上:回来的先后乱不了,库里最后存的就是最后按的
    expect(calls.map((c) => c.x)).toEqual([51]);
    expect(saver.busy('bg1')).toBe(true);
    calls[0].done();
    await settle();
    // 51 回来了,但 53 还没存:草稿不能清(清了画面会被拽回 51)
    expect(onSettled).not.toHaveBeenCalled();
    expect(calls.map((c) => c.x)).toEqual([51, 53]);
    calls[1].done();
    await settle();
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledWith('bg1', 53);
    expect(saver.busy('bg1')).toBe(false);
  });

  it('停手没满 400ms 就关掉这一栏:flush 马上把没写的写掉', () => {
    const { calls, send } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    saver.set('bg1', 60, 50);
    vi.advanceTimersByTime(100);
    saver.flush();
    expect(calls.map((c) => [c.id, c.x])).toEqual([['bg1', 60]]);
    // 定时器也停了,不会再写一次
    vi.advanceTimersByTime(1000);
    expect(calls).toHaveLength(1);
  });

  it('换一张背景接着调:上一张没写的先写掉,不会被新的盖掉', async () => {
    const { calls, send } = fakeSend();
    const onSettled = vi.fn();
    const saver = focusSaver({ send, onSettled });
    saver.set('bg1', 40, 50);
    saver.set('bg2', 70, 50);
    expect(calls.map((c) => [c.id, c.x])).toEqual([['bg1', 40]]);
    calls[0].done();
    await settle();
    expect(onSettled).toHaveBeenCalledWith('bg1', 40);
    vi.advanceTimersByTime(400);
    expect(calls.map((c) => [c.id, c.x])).toEqual([
      ['bg1', 40],
      ['bg2', 70],
    ]);
  });

  it('两张背景来回调:同一张排着的旧值作废,只写它最后那个', async () => {
    const { calls, send, db } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    saver.set('bg1', 51, 50);
    vi.advanceTimersByTime(400);
    // 51 在路上;bg1 又调到 52,换到 bg2(52 排进队),再回来把 bg1 调到 53
    saver.set('bg1', 52, 50);
    saver.set('bg2', 70, 40);
    saver.set('bg1', 53, 50);
    calls[0].done();
    await settle();
    calls[1].done();
    await settle();
    vi.advanceTimersByTime(400);
    calls[2].done();
    await settle();
    expect(calls.map((c) => [c.id, c.x])).toEqual([
      ['bg1', 51],
      ['bg2', 70],
      ['bg1', 53],
    ]);
    expect(db).toEqual({ bg1: 53, bg2: 70 });
  });

  it('调完焦点马上删掉这张背景:排着没写的不再发(不然删完还 PUT 一次,报找不到)', () => {
    const { calls, send } = fakeSend();
    const saver = focusSaver({ send, onSettled: vi.fn() });
    saver.set('bg1', 45, 50);
    saver.drop('bg1');
    expect(saver.busy('bg1')).toBe(false);
    vi.advanceTimersByTime(1000);
    saver.flush();
    expect(calls).toHaveLength(0);
  });

  it('写库失败(外面已经报过错、重新读过)也算这次完了,草稿照样清掉、换成库里的值', async () => {
    const onSettled = vi.fn();
    const saver = focusSaver({ send: () => Promise.reject(new Error('500')), onSettled });
    saver.set('bg1', 30, 50);
    vi.advanceTimersByTime(400);
    await settle();
    expect(onSettled).toHaveBeenCalledWith('bg1', 30);
    expect(saver.busy('bg1')).toBe(false);
  });
});
