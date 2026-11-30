/**
 * 插件页按卡读素材(useCardView)的 30 秒缓存:看的是当前卡时,调试台这边这张卡的素材签名变了(素材页换了立绘包、
 * 卡编辑器换了音色),重开插件页就要重读,不能还拿旧包;签名没变照旧用缓存,不多读。
 * 前端测试跑在 node 里,没有 DOM:react 的几个 hook 换成下面的迷你运行时,hook 当普通函数调。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

/** 迷你 hooks 运行时:一次只挂一个组件;render 完按依赖变没变跑 effect;unmount 跑全部清理 */
const rt = vi.hoisted(() => {
  type Deps = readonly unknown[] | undefined;
  interface Slot {
    ready?: boolean;
    value?: unknown;
    deps?: Deps;
    cleanup?: () => void;
  }
  let slots: Slot[] = [];
  let at = 0;
  let queued: (() => void)[] = [];
  const changed = (a: Deps, b: Deps) => !a || !b || a.length !== b.length || a.some((x, k) => !Object.is(x, b[k]));
  const next = (): Slot => (slots[at++] ??= {});
  const useState = (init: unknown) => {
    const s = next();
    if (!s.ready) {
      s.ready = true;
      s.value = typeof init === 'function' ? (init as () => unknown)() : init;
    }
    const set = (v: unknown) => {
      s.value = typeof v === 'function' ? (v as (p: unknown) => unknown)(s.value) : v;
    };
    return [s.value, set];
  };
  const useMemo = (fn: () => unknown, deps: Deps) => {
    const s = next();
    if (!s.ready || changed(s.deps, deps)) {
      s.ready = true;
      s.value = fn();
      s.deps = deps;
    }
    return s.value;
  };
  const useCallback = (fn: unknown, deps: Deps) => useMemo(() => fn, deps);
  const useEffect = (fn: () => void | (() => void), deps?: Deps) => {
    const s = next();
    if (s.ready && !changed(s.deps, deps)) return;
    s.ready = true;
    s.deps = deps;
    queued.push(() => {
      s.cleanup?.();
      const c = fn();
      s.cleanup = typeof c === 'function' ? c : undefined;
    });
  };
  return {
    useState,
    useMemo,
    useCallback,
    useEffect,
    render<T>(body: () => T): T {
      at = 0;
      queued = [];
      const out = body();
      const run = queued;
      queued = [];
      run.forEach((f) => f());
      return out;
    },
    unmount() {
      slots.forEach((s) => s.cleanup?.());
      slots = [];
    },
  };
});

vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: rt.useState,
  useMemo: rt.useMemo,
  useCallback: rt.useCallback,
  useEffect: rt.useEffect,
}));

/** 假后端:db.pack 是这张卡现在绑的立绘包;reads 记读了几轮 */
const db = vi.hoisted(() => ({ pack: 'packA', reads: 0 }));

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  debugApi: {
    getCardSpritePacks: async () => {
      db.reads += 1;
      return { pack_ids: [db.pack], current: db.pack };
    },
    // 认词名单按第一张立绘的包算(pack:<包 id>)
    listCardSprites: async () => [
      { id: `s-${db.pack}`, pack_id: db.pack, label: '平静', aliases: [], description: '', has_image: true, image_version: 1, sort: 0, enabled: true },
    ],
    listSpritePacks: async () => [
      { id: 'packA', name: '旧包' },
      { id: 'packB', name: '新包' },
    ],
    getCardScenePacks: async () => ({ bg: [], bgm: [] }),
    listScenePacks: async () => [],
    getCardCgPacks: async () => [],
    listCgPacks: async () => [],
    getCardVoices: async () => ({ main: null, extras: [] }),
    cardPrefs: async () => ({}),
    listSceneAssets: async () => [],
    listCgAssets: async () => [],
  },
}));

const { useCardView } = await import('./useCardView');

const flush = () => new Promise<void>((r) => setTimeout(r, 0));

/** 挂上(或重画)一次、等读库回来再画一次,返回最后画出来的 */
async function show(card: { id: string; name: string }, stamp?: string) {
  rt.render(() => useCardView(card, [], stamp));
  await flush();
  await flush();
  return rt.render(() => useCardView(card, [], stamp));
}

afterEach(() => {
  rt.unmount();
  vi.restoreAllMocks();
});

describe('useCardView:插件页按卡缓存 30 秒', () => {
  it('去素材页换了立绘包再回插件页(签名变了):重读,显示新包', async () => {
    const card = { id: 'card-swap', name: '她' };
    db.pack = 'packA';
    db.reads = 0;
    expect((await show(card, 'packA|1')).spritePack?.id).toBe('packA');
    rt.unmount();
    // 素材页「给她用」写了库,调试台那边的 currentAssets 也跟着变了
    db.pack = 'packB';
    const view = await show(card, 'packB|1');
    expect(view.spritePack?.id).toBe('packB');
    expect(view.facts?.listRef).toBe('pack:packB');
    expect(db.reads).toBe(2);
  });

  it('插件页开着时签名变了(卡编辑器、游戏里换的):也重读', async () => {
    const card = { id: 'card-live', name: '她' };
    db.pack = 'packA';
    db.reads = 0;
    await show(card, 'packA|1');
    db.pack = 'packB';
    expect((await show(card, 'packB|1')).spritePack?.id).toBe('packB');
  });

  it('30 秒内重开、签名没变:用缓存,不再读', async () => {
    const card = { id: 'card-same', name: '她' };
    db.pack = 'packA';
    db.reads = 0;
    await show(card, 'packA|1');
    rt.unmount();
    expect((await show(card, 'packA|1')).spritePack?.id).toBe('packA');
    expect(db.reads).toBe(1);
  });

  it('看的不是当前卡(不传签名):只看时间,30 秒内不重读', async () => {
    const card = { id: 'card-other', name: '别人' };
    db.pack = 'packA';
    db.reads = 0;
    await show(card);
    rt.unmount();
    db.pack = 'packB';
    expect((await show(card)).spritePack?.id).toBe('packA');
    expect(db.reads).toBe(1);
  });

  it('过了 30 秒重开:重读', async () => {
    const card = { id: 'card-old', name: '她' };
    db.pack = 'packA';
    db.reads = 0;
    await show(card, 'packA|1');
    rt.unmount();
    const now = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(now + 31_000);
    db.pack = 'packB';
    expect((await show(card, 'packA|1')).spritePack?.id).toBe('packB');
  });
});
