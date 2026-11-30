/**
 * 「让指导模型读卡写一版」和画之前的「记住她的样子」:读的、写回的都是点的那张卡。
 * 用迷你 hooks 运行时(miniHooks.testkit.ts)直接跑 useImageGen 和 ConsoleSettings,后端换成内存里的假接口。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatEntry, SwipeInfo } from '../../lib/chatEntry';
import type { IllustrationsInput, IllustrationsState } from '../cartridges';
import type { LookResult } from './api';
import { normalizeCardPrefs, type CardImagePrefs } from './config';
import { ConsoleSettings } from './ConsoleSettings';
import { findElements, flush, Host, settle } from './miniHooks.testkit';
import { useImageGen, type DrawTarget, type ImageGenStore } from './useImageGen';

// react 的几个 hooks 换成迷你运行时,别的照用真的
vi.mock('react', async (importOriginal) => {
  const { miniHooks } = await import('./miniHooks.testkit');
  return { ...(await importOriginal<typeof import('react')>()), ...miniHooks };
});

/** 假后端:card_prefs 存在内存里;读卡写长相要测试手动放行;某张卡的 card_prefs 可以先压着不回 */
const fake = vi.hoisted(() => {
  const state = {
    prefs: {} as Record<string, Record<string, unknown>>,
    puts: [] as [string, string, unknown][],
    looks: [] as { card_id: string }[],
    answer: [] as ((r: unknown) => void)[],
    hold: {} as Record<string, Promise<void>>,
    /** 写这几张卡的 card_prefs 会失败 */
    failPut: {} as Record<string, boolean>,
  };
  const debugApi = {
    cardPrefs: async (cardId: string) => {
      await state.hold[cardId];
      return JSON.parse(JSON.stringify(state.prefs[cardId] ?? {})) as Record<string, unknown>;
    },
    putCardPref: async (cardId: string, key: string, value: unknown) => {
      if (state.failPut[cardId]) throw new Error('磁盘满了');
      state.puts.push([cardId, key, value]);
      state.prefs[cardId] = { ...state.prefs[cardId], [key]: value };
      return { key, value };
    },
  };
  const imagegenApi = {
    defaults: async () => null,
    connections: async () => [],
    connectionUsage: async () => ({}),
    images: async () => [],
    look: (req: { card_id: string }) => {
      state.looks.push(req);
      return new Promise((resolve) => state.answer.push(resolve));
    },
    plan: async () => {
      throw new Error('测试里不构思');
    },
  };
  return { state, debugApi, imagegenApi };
});

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  debugApi: fake.debugApi,
}));
vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  imagegenApi: fake.imagegenApi,
}));
// 每张卡的 imagegen.setup 不是这里要测的:一律当已经读到、用默认设置
vi.mock('./useCardSetup', async () => {
  const { DEFAULT_IMAGEGEN_CONFIG } = await import('./config');
  const { blankSetup, DEFAULT_LIBRARY } = await import('./setup');
  const library = { library: DEFAULT_LIBRARY, changeLibrary: () => {} };
  const byCard = new Map<string | null, unknown>();
  return {
    useStyleLibrary: () => library,
    useCardSetup: (cardId: string | null) => {
      if (!byCard.has(cardId)) {
        byCard.set(cardId, {
          setup: cardId ? blankSetup() : null,
          config: DEFAULT_IMAGEGEN_CONFIG,
          changeConfig: () => {},
          configFor: () => DEFAULT_IMAGEGEN_CONFIG,
          setConn: () => {},
          reload: () => {},
          flush: async () => {},
        });
      }
      return byCard.get(cardId);
    },
  };
});

const KEY = 'plugin.imagegen';
const prefsOf = (name: string, o: Partial<CardImagePrefs> = {}): CardImagePrefs => ({
  nameTag: `${name}_tag`,
  look: `${name} 手写的长相`,
  outfit: `${name}_outfit`,
  negative: `${name}_neg`,
  gender: 'female',
  sfwOnly: true,
  ref: { kind: 'off', id: null, sha: null, style: false, strength: 1 },
  ...o,
});
const LOOK: LookResult = { tags: 'model written look', outfit: 'model outfit', gender: 'male', name_tag: 'model_tag', ms: 1200 };
const saved = (cardId: string) => normalizeCardPrefs(fake.state.prefs[cardId]?.[KEY]);
const putCards = () => fake.state.puts.map(([id]) => id);

// changePrefs 停手半秒才写库:setTimeout 记下来,测试里手动放
let timers = new Map<number, () => void>();
let timerSeq = 0;
const runTimers = async () => {
  const due = [...timers.values()];
  timers = new Map();
  due.forEach((fn) => fn());
  await flush();
};

const notify = vi.fn();
const NO_ENTRIES: readonly ChatEntry[] = [];
const inputFor = (cardId: string): IllustrationsInput => ({
  notify,
  cardId,
  cardName: `${cardId}卡`,
  chatId: `chat-${cardId}`,
  charName: cardId,
  userName: '我',
  entries: NO_ENTRIES,
  patchEntry: () => {},
  connections: [],
});

/** 调试台当前那张卡的生图状态;input 换了就是在右栏换了卡 */
let input = inputFor('A');
const game = () => new Host(() => useImageGen(input));
const storeOf = (h: Host<IllustrationsState>): ImageGenStore => {
  const panel = h.out!.panel!;
  const el = panel.render({ profiles: [], card: null, mainVoice: null });
  return findElements(el, (p) => 'store' in p)[0].store as ImageGenStore;
};
/** 插件抽屉:看的是 card 那张卡(可以不是当前那张) */
let viewing = { id: 'B', name: 'B卡' };
const drawer = (g: Host<IllustrationsState>) => new Host(() => ConsoleSettings({ store: storeOf(g), card: viewing }));
const viewOf = (d: Host<unknown>): ImageGenStore => findElements(d.out, (p) => 'store' in p)[0].store as ImageGenStore;

beforeEach(() => {
  fake.state.prefs = { A: { [KEY]: prefsOf('A') }, B: { [KEY]: prefsOf('B', { sfwOnly: false }) }, C: { [KEY]: prefsOf('C') } };
  fake.state.puts = [];
  fake.state.looks = [];
  fake.state.answer = [];
  fake.state.hold = {};
  fake.state.failPut = {};
  timers = new Map();
  notify.mockClear();
  input = inputFor('A');
  viewing = { id: 'B', name: 'B卡' };
  vi.stubGlobal('window', {
    setTimeout: (fn: () => void) => {
      timers.set(++timerSeq, fn);
      return timerSeq;
    },
    clearTimeout: (id?: number) => {
      if (id !== undefined) timers.delete(id);
    },
    innerWidth: 1280,
    innerHeight: 720,
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('插件抽屉里看另一张卡时点「让指导模型读卡写一版」', () => {
  it('读的、写回的都是看的那张卡 B,调试台当前那张卡 A 一个字不动', async () => {
    const g = game();
    const d = drawer(g);
    await settle(g, d);
    expect(viewOf(d).cardId).toBe('B');
    expect(viewOf(d).prefs.look).toBe('B 手写的长相');

    const asking = viewOf(d).askLook();
    await flush();
    expect(fake.state.looks.map((r) => r.card_id)).toEqual(['B']);
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g, d);
    await runTimers();

    expect(putCards()).toEqual(['B']);
    expect(saved('B')).toEqual({ ...prefsOf('B', { sfwOnly: false }), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    expect(viewOf(d).prefs.look).toBe(LOOK.tags);
    expect(saved('A')).toEqual(prefsOf('A'));
    expect(storeOf(g).prefs).toEqual(prefsOf('A'));
    expect(notify).toHaveBeenCalledWith('ok', expect.stringContaining('B卡'));
  });

  it('等的时候抽屉换去看卡 C:写进 B 的库,C 和当前卡 A 都不动', async () => {
    const g = game();
    const d = drawer(g);
    await settle(g, d);
    const asking = viewOf(d).askLook();
    viewing = { id: 'C', name: 'C卡' };
    await settle(g, d);
    expect(viewOf(d).prefs.look).toBe('C 手写的长相');
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g, d);
    await runTimers();

    expect(fake.state.looks.map((r) => r.card_id)).toEqual(['B']);
    expect(putCards()).toEqual(['B']);
    expect(saved('B').look).toBe(LOOK.tags);
    expect(saved('B').negative).toBe('B_neg');
    expect(saved('C')).toEqual(prefsOf('C'));
    expect(viewOf(d).prefs).toEqual(prefsOf('C'));
    expect(saved('A')).toEqual(prefsOf('A'));
  });

  it('换去看的卡 C 还没读到时就回来了:照样写进 B,C 读到以后是 C 自己的', async () => {
    const g = game();
    const d = drawer(g);
    await settle(g, d);
    const asking = viewOf(d).askLook();
    let release = () => {};
    fake.state.hold.C = new Promise<void>((r) => {
      release = r;
    });
    viewing = { id: 'C', name: 'C卡' };
    await settle(g, d);
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g, d);
    await runTimers();
    release();
    await settle(g, d);
    await runTimers();

    expect(putCards()).toEqual(['B']);
    expect(saved('B')).toEqual({ ...prefsOf('B', { sfwOnly: false }), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    expect(viewOf(d).cardId).toBe('C');
    expect(viewOf(d).prefs).toEqual(prefsOf('C'));
    expect(saved('A')).toEqual(prefsOf('A'));
  });

  it('换去看的卡 C 刚读到、界面还没重画时就回来了:C 照常显示、能改,写好的长相进 B', async () => {
    const g = game();
    const d = drawer(g);
    await settle(g, d);
    const asking = viewOf(d).askLook();
    let release = () => {};
    fake.state.hold.C = new Promise<void>((r) => {
      release = r;
    });
    viewing = { id: 'C', name: 'C卡' };
    d.render(); // 抽屉换到 C,发出读 C 的请求(先压着)
    await flush();
    release();
    await flush(); // C 读回来了,还没重画
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g, d);
    await runTimers();

    expect(putCards()).toEqual(['B']);
    expect(saved('B')).toEqual({ ...prefsOf('B', { sfwOnly: false }), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    expect(viewOf(d).cardId).toBe('C');
    expect(viewOf(d).prefs).toEqual(prefsOf('C'));
    viewOf(d).changePrefs({ ...viewOf(d).prefs, negative: 'C 改过' });
    await settle(g, d);
    await runTimers();
    expect(saved('C').negative).toBe('C 改过');
    expect(saved('A')).toEqual(prefsOf('A'));
  });
});

describe('读卡写长相的几秒里调试台换了卡', () => {
  it('「让指导模型读卡写一版」:A 只换长相那几项、「只画全年龄」还开着;换过去的 B 照常能改', async () => {
    const g = game();
    await settle(g);
    const asking = storeOf(g).askLook();
    input = inputFor('B');
    await settle(g);
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g);
    await runTimers();

    expect(saved('A')).toEqual({ ...prefsOf('A'), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    expect(saved('A').sfwOnly).toBe(true);
    // 这时界面上是 B:提示里带上写的是哪张卡
    expect(notify).toHaveBeenCalledWith('ok', expect.stringContaining('A卡'));
    // B 没被弄成「还没读到」:界面是 B 的值,改了写进 B
    expect(storeOf(g).cardId).toBe('B');
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
    storeOf(g).changePrefs({ ...storeOf(g).prefs, look: 'B 改过' });
    await settle(g);
    expect(storeOf(g).prefs.look).toBe('B 改过');
    await runTimers();
    expect(saved('B').look).toBe('B 改过');
    expect(saved('B').nameTag).toBe('B_tag');
  });

  it('「让指导模型读卡写一版」回来时 B 还没读到:A 照样只换长相那几项,不拿默认值盖', async () => {
    const g = game();
    await settle(g);
    const asking = storeOf(g).askLook();
    let release = () => {};
    fake.state.hold.B = new Promise<void>((r) => {
      release = r;
    });
    input = inputFor('B');
    await settle(g);
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g);
    await runTimers();

    expect(saved('A')).toEqual({ ...prefsOf('A'), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    release();
    await settle(g);
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
  });

  it('画之前「记住她的样子」:A 写进 A 的库,换过去的 B 不卡住', async () => {
    fake.state.prefs.A = { [KEY]: prefsOf('A', { look: '' }) };
    const g = game();
    await settle(g);
    const reply: ChatEntry = {
      id: 'e1',
      role: 'assistant',
      swipes: ['x'],
      swipeIndex: 0,
      swipeInfo: [{ sendDate: '' } as SwipeInfo],
      overswipe: 'regenerate',
    };
    const target: DrawTarget = { entry: reply, line: 0, lines: [], place: null };
    const planning = storeOf(g).plan(target, '');
    await flush();
    expect(fake.state.looks.map((r) => r.card_id)).toEqual(['A']);
    input = inputFor('B');
    await settle(g);
    fake.state.answer[0](LOOK);
    await planning;
    await settle(g);
    await runTimers();

    expect(saved('A')).toEqual({ ...prefsOf('A'), look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
    expect(notify).toHaveBeenCalledWith('ok', expect.stringContaining('A卡'));
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
    storeOf(g).changePrefs({ ...storeOf(g).prefs, sfwOnly: true });
    await settle(g);
    await runTimers();
    expect(saved('B').sfwOnly).toBe(true);
  });

  it('画之前「记住她的样子」换卡以后写库失败:只报失败,不先报写好了', async () => {
    fake.state.prefs.A = { [KEY]: prefsOf('A', { look: '' }) };
    const g = game();
    await settle(g);
    const reply: ChatEntry = {
      id: 'e1',
      role: 'assistant',
      swipes: ['x'],
      swipeIndex: 0,
      swipeInfo: [{ sendDate: '' } as SwipeInfo],
      overswipe: 'regenerate',
    };
    const planning = storeOf(g).plan({ entry: reply, line: 0, lines: [], place: null }, '');
    await flush();
    input = inputFor('B');
    await settle(g);
    fake.state.failPut.A = true;
    fake.state.answer[0](LOOK);
    await planning;
    await settle(g);

    expect(notify).toHaveBeenCalledWith('error', expect.stringContaining('保存失败'));
    expect(notify).not.toHaveBeenCalledWith('ok', expect.stringContaining('读卡写了一版'));
    expect(saved('A').look).toBe('');
  });

  it('旧画面上的改动换卡以后才回来(比如参考图传完):写进原来那张卡 A,换过去的 B 不卡住', async () => {
    const g = game();
    await settle(g);
    // 点上传时那次渲染的(A 的);传的几秒里右栏换成了 B
    const stale = storeOf(g);
    input = inputFor('B');
    await settle(g);
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
    const uploaded = { ...stale.prefs.ref, kind: 'upload' as const, id: 'refA', sha: 'shaA' };
    stale.changePrefs({ ...stale.prefs, ref: uploaded });
    await settle(g);
    await runTimers();

    expect(saved('A')).toEqual({ ...prefsOf('A'), ref: uploaded });
    expect(storeOf(g).cardId).toBe('B');
    expect(storeOf(g).prefs).toEqual(prefsOf('B', { sfwOnly: false }));
    storeOf(g).changePrefs({ ...storeOf(g).prefs, look: 'B 改过' });
    await settle(g);
    await runTimers();
    expect(saved('B')).toEqual({ ...prefsOf('B', { sfwOnly: false }), look: 'B 改过' });
  });

  it('没换卡:照旧写进当前这张卡,等的时候改过的别的栏也留着', async () => {
    const g = game();
    await settle(g);
    const asking = storeOf(g).askLook();
    storeOf(g).changePrefs({ ...storeOf(g).prefs, negative: '等的时候改的' });
    await settle(g);
    fake.state.answer[0](LOOK);
    await asking;
    await settle(g);
    await runTimers();

    expect(storeOf(g).prefs.look).toBe(LOOK.tags);
    expect(storeOf(g).prefs.negative).toBe('等的时候改的');
    expect(saved('A')).toEqual({ ...prefsOf('A'), negative: '等的时候改的', look: LOOK.tags, outfit: LOOK.outfit, gender: 'male', nameTag: 'model_tag' });
  });
});
