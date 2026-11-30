import type { ReactElement, ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { BudgetReport } from '../lib/assembler';
import { BudgetBar } from './BudgetBar';

/**
 * 前端测试跑在 node 里,没有 DOM。这里把 React 的几个 hook 换成假的,把组件当普通函数跑:
 * 状态按调用顺序存在 slots 里、跨渲染保留;effect 在渲染完以后、依赖变了才跑。
 * 按键的时候,输入框的 blur() 直接调同一次渲染里的 onBlur —— 和真 React 一样:
 * keydown 里调 blur() 会同步触发 onBlur,那时 setText 还没重渲染,onBlur 拿到的是旧的闭包
 */
const fake = vi.hoisted(() => {
  const slots: unknown[] = [];
  let cursor = 0;
  let pending: (() => void)[] = [];
  return {
    reset() {
      slots.length = 0;
    },
    begin() {
      cursor = 0;
      pending = [];
    },
    /** 跑这次渲染攒下的 effect;返回有没有跑 */
    flush() {
      const fns = pending;
      pending = [];
      fns.forEach((f) => f());
      return fns.length > 0;
    },
    useState(init: unknown) {
      const k = cursor++;
      if (!(k in slots)) slots[k] = typeof init === 'function' ? (init as () => unknown)() : init;
      const set = (v: unknown) => {
        slots[k] = typeof v === 'function' ? (v as (p: unknown) => unknown)(slots[k]) : v;
      };
      return [slots[k], set];
    },
    useRef(init: unknown) {
      const k = cursor++;
      if (!(k in slots)) slots[k] = { current: init };
      return slots[k];
    },
    useEffect(fn: () => unknown, deps?: unknown[]) {
      const k = cursor++;
      const first = !(k in slots);
      const prev = slots[k] as unknown[] | undefined;
      if (first || !deps || !prev || deps.some((d, j) => !Object.is(d, prev[j]))) {
        slots[k] = deps;
        pending.push(() => void fn());
      }
    },
  };
});

vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: fake.useState,
  useRef: fake.useRef,
  useEffect: fake.useEffect,
}));

type El = ReactElement<Record<string, any>>;

/** 在元素树里找 className 带 cls 的那个元素 */
function findByClass(node: ReactNode, cls: string): El | null {
  if (Array.isArray(node)) {
    for (const n of node) {
      const hit = findByClass(n, cls);
      if (hit) return hit;
    }
    return null;
  }
  if (!node || typeof node !== 'object' || !('props' in node)) return null;
  const el = node as El;
  if (typeof el.props.className === 'string' && el.props.className.split(' ').includes(cls)) return el;
  return findByClass(el.props.children as ReactNode, cls);
}

const report: BudgetReport = {
  limit: 32000,
  fixedTokens: 3000,
  presetTokens: 2000,
  cardTokens: 1000,
  historyTokens: 20000,
  parts: { preset: 2000, card: 1000, persona: 0, examples: 0, worldInfo: 0, history: 20000 },
  droppedCount: 0,
  droppedTokens: 0,
  overflow: false,
  forcedLastMessage: false,
  firstKeptHistoryIndex: 0,
};

/** 挂一个预算框;外层照真的那样:onChange 收到的值下一次渲染就当 value 传回来 */
function mount(initial: number | null) {
  fake.reset();
  const changes: (number | null)[] = [];
  let value = initial;
  let tree: El | null = null;
  const render = () => {
    // effect 里改了状态就再渲染一遍,直到没有 effect 要跑
    for (let n = 0; n < 5; n++) {
      fake.begin();
      tree = BudgetBar({
        report,
        value,
        onChange: (v) => {
          changes.push(v);
          value = v;
        },
        range: 65536,
        onRange: () => {},
      }) as El;
      if (!fake.flush()) break;
    }
  };
  render();
  const input = () => findByClass(tree, 'budget-input')!;
  const press = (key: string) => {
    const el = input();
    el.props.onKeyDown({
      key,
      nativeEvent: { isComposing: false },
      currentTarget: { blur: () => el.props.onBlur() },
      target: { blur: () => el.props.onBlur() },
    });
    render();
  };
  return {
    changes,
    input,
    focus() {
      input().props.onFocus();
      render();
    },
    type(text: string) {
      input().props.onChange({ target: { value: text } });
      render();
    },
    blur() {
      input().props.onBlur();
      render();
    },
    press,
  };
}

describe('BudgetBar 上下文预算框', () => {
  it('删光了按 Esc:不关截断,框里回到原来的 32000', () => {
    const box = mount(32000);
    box.focus();
    box.type('');
    box.press('Escape');
    expect(box.changes).toEqual([]);
    expect(box.input().props.value).toBe('32000');
  });

  it('打成 200000 再按 Esc:不存,框里回到 32000', () => {
    const box = mount(32000);
    box.focus();
    box.type('200000');
    box.press('Escape');
    expect(box.changes).toEqual([]);
    expect(box.input().props.value).toBe('32000');
  });

  it('按过 Esc 以后再改,回车照常存', () => {
    const box = mount(32000);
    box.focus();
    box.type('200000');
    box.press('Escape');
    box.focus();
    box.type('48000');
    box.press('Enter');
    expect(box.changes).toEqual([48000]);
    expect(box.input().props.value).toBe('48000');
  });

  it('回车 / 点别处照常提交:清空 = 关', () => {
    const enter = mount(32000);
    enter.focus();
    enter.type('64000');
    enter.press('Enter');
    expect(enter.changes).toEqual([64000]);

    const off = mount(32000);
    off.focus();
    off.type('');
    off.blur();
    expect(off.changes).toEqual([null]);
    expect(off.input().props.value).toBe('');
  });

  it('乱填的点别处弹回原值,不存', () => {
    const box = mount(32000);
    box.focus();
    box.type('abc');
    box.blur();
    expect(box.changes).toEqual([]);
    expect(box.input().props.value).toBe('32000');
  });
});
