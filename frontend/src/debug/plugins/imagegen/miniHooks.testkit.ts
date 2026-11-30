/**
 * 测试用的迷你 hooks 运行时:仓库没有 jsdom / testing-library,组件和 hook 直接当函数调。
 * 测试文件开头 vi.mock('react', …) 把 useState / useRef / useMemo / useCallback / useEffect 换成这里的(别的照用真的);
 * 这个文件自己不 import react,mock 的工厂里才能 import 它。
 *
 * 一个 Host = 一个挂着的组件:按调用顺序记 hooks;render 完按依赖变没变跑 effect(先跑上一次的清理)。
 * setState 只记下新值、不自动重画,测试自己调 render / settle(重画几轮、中间让异步跑完)。
 */

type Deps = readonly unknown[] | undefined;

interface Slot {
  ready?: boolean;
  value?: unknown;
  deps?: Deps;
  /** useState 的 setter:和 React 一样,每次 render 都是同一个函数 */
  set?: unknown;
  cleanup?: () => void;
}

let current: Host<unknown> | null = null;

const changed = (a: Deps, b: Deps) =>
  !a || !b || a.length !== b.length || a.some((x, i) => !Object.is(x, b[i]));

export class Host<T> {
  private readonly slots: Slot[] = [];
  private index = 0;
  private effects: (() => void)[] = [];
  private readonly body: () => T;
  /** 最近一次 render 的结果 */
  out: T | undefined;

  // 不用参数属性(tsconfig 开了 erasableSyntaxOnly)
  constructor(body: () => T) {
    this.body = body;
  }

  render(): T {
    const prev = current;
    current = this as Host<unknown>;
    this.index = 0;
    this.effects = [];
    try {
      this.out = this.body();
    } finally {
      current = prev;
    }
    const run = this.effects;
    this.effects = [];
    run.forEach((fn) => fn());
    return this.out;
  }

  /** 拿当前这次 render 的下一个 hook 位置 */
  slot(): Slot {
    const i = this.index++;
    this.slots[i] ??= {};
    return this.slots[i];
  }

  queue(fn: () => void): void {
    this.effects.push(fn);
  }
}

function slot(): Slot {
  if (!current) throw new Error('hooks 只能在 Host.render 里调');
  return current.slot();
}

function state<S>(init: S | (() => S)): [S, (next: S | ((prev: S) => S)) => void] {
  const s = slot();
  if (!s.ready) {
    s.ready = true;
    s.value = typeof init === 'function' ? (init as () => S)() : init;
    s.set = (next: S | ((prev: S) => S)) => {
      s.value = typeof next === 'function' ? (next as (prev: S) => S)(s.value as S) : next;
    };
  }
  return [s.value as S, s.set as (next: S | ((prev: S) => S)) => void];
}

function ref<V>(init: V): { current: V } {
  const s = slot();
  if (!s.ready) {
    s.ready = true;
    s.value = { current: init };
  }
  return s.value as { current: V };
}

function memo<V>(fn: () => V, deps: Deps): V {
  const s = slot();
  if (!s.ready || changed(s.deps, deps)) {
    s.ready = true;
    s.value = fn();
    s.deps = deps;
  }
  return s.value as V;
}

function callback<F>(fn: F, deps: Deps): F {
  return memo(() => fn, deps);
}

function effect(fn: () => void | (() => void), deps?: Deps): void {
  const host = current;
  const s = slot();
  if (s.ready && !changed(s.deps, deps)) return;
  s.ready = true;
  s.deps = deps;
  host!.queue(() => {
    s.cleanup?.();
    const c = fn();
    s.cleanup = typeof c === 'function' ? c : undefined;
  });
}

// 名字不叫 useXxx:lint 会把它们当真 hooks 查依赖
export const miniHooks = { useState: state, useRef: ref, useMemo: memo, useCallback: callback, useEffect: effect };

/** 让排着的 promise / setTimeout(0) 跑完 */
export const flush = () => new Promise<void>((r) => setTimeout(r, 0));

/** 几个组件一起重画几轮,每轮中间让异步跑完(读库、effect 里发的请求回来) */
export async function settle(...hosts: Host<unknown>[]): Promise<void> {
  for (let round = 0; round < 6; round++) {
    hosts.forEach((h) => h.render());
    await flush();
  }
  hosts.forEach((h) => h.render());
}

/** 在一棵还没画出来的 React 元素树里找元素(子组件不调,只翻 props 里的元素和数组) */
export function findElements(node: unknown, ok: (props: Record<string, unknown>) => boolean): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = [];
  const walk = (n: unknown) => {
    if (Array.isArray(n)) {
      n.forEach(walk);
      return;
    }
    if (!n || typeof n !== 'object' || !('props' in n)) return;
    const props = (n as { props: Record<string, unknown> }).props;
    if (ok(props)) out.push(props);
    Object.values(props).forEach(walk);
  };
  walk(node);
  return out;
}
