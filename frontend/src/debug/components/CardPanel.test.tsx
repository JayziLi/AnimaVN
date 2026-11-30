import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { EMPTY_CARD, type TavernCard } from '../lib/cardParser';
import { CardPanel } from './CardPanel';

/**
 * 「在卡 A 翻到第 3 条开场白,再切到卡 B」要同一个组件先后画两张卡,还得点按钮、在框里打字。
 * node 里没有 DOM,这里把 react 的 useState 换成一个小本子:状态按调用顺序记着,
 * 直接调 CardPanel 这个函数拿到元素树,按 title / placeholder 找到按钮和输入框,调它们的 onClick / onChange。
 * 渲染时改了状态就再画一遍(React 也是这样),直到不再变
 */
const hooks = vi.hoisted(() => ({ slots: [] as unknown[], at: 0, dirty: false }));
vi.mock('react', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react')>();
  return {
    ...actual,
    useState: (init: unknown) => {
      const i = hooks.at++;
      if (!(i in hooks.slots)) hooks.slots[i] = typeof init === 'function' ? (init as () => unknown)() : init;
      const set = (v: unknown) => {
        const next = typeof v === 'function' ? (v as (p: unknown) => unknown)(hooks.slots[i]) : v;
        if (!Object.is(next, hooks.slots[i])) hooks.dirty = true;
        hooks.slots[i] = next;
      };
      return [hooks.slots[i], set];
    },
  };
});

type Props = Parameters<typeof CardPanel>[0];
type El = ReactElement<Record<string, unknown> & { children?: ReactNode }>;

const noop = () => {};
const card = (o: Partial<TavernCard>): TavernCard => ({ ...EMPTY_CARD, ...o });
const A = card({ name: 'A', first_mes: 'A 的开场白', alternate_greetings: ['A-其他1', 'A-其他2'] });

function props(c: TavernCard, selectedId: string, onChange: Props['onChange'] = noop): Props {
  return {
    card: c,
    avatarUrl: null,
    collapsed: false,
    saved: [],
    selectedId,
    view: 'editor',
    avatars: new Map(),
    onNeedAvatars: noop,
    saveState: 'idle',
    busy: false,
    onToggleCollapse: noop,
    onToggleView: noop,
    onChange,
    onSelectCard: noop,
    onNew: noop,
    onDuplicate: noop,
    onDelete: noop,
    onImport: noop,
    onExport: noop,
    onOpenStudio: noop,
    onPickAvatar: noop,
  };
}

/** 画一遍(渲染时改了状态就重画,和 React 一样) */
function render(p: Props): El {
  for (let n = 0; n < 5; n++) {
    hooks.at = 0;
    hooks.dirty = false;
    const tree = CardPanel(p) as El;
    if (!hooks.dirty) return tree;
  }
  throw new Error('渲染时状态一直在变');
}

function all(node: ReactNode, out: El[] = []): El[] {
  if (Array.isArray(node)) {
    for (const n of node) all(n, out);
  } else if (node && typeof node === 'object' && 'props' in node) {
    const el = node as El;
    out.push(el);
    all(el.props.children, out);
  }
  return out;
}

const textOf = (node: ReactNode): string =>
  Array.isArray(node) ? node.map(textOf).join('') : typeof node === 'string' || typeof node === 'number' ? String(node) : '';

const greetingBox = (tree: El) =>
  all(tree).find((e) => e.type === 'textarea' && e.props.placeholder === '（角色说的第一句话）')!;
const hint = (tree: El) => textOf(all(tree).find((e) => e.props.className === 'block-edit-hint')!.props.children);
const hasDelete = (tree: El) => all(tree).some((e) => textOf(e.props.children) === '删除这条');
const next = (tree: El) => all(tree).find((e) => e.type === 'button' && e.props.title === '下一条')!;
const click = (el: El) => (el.props.onClick as () => void)();
const type = (el: El, value: string) => (el.props.onChange as (e: unknown) => void)({ target: { value } });

/** 在卡 A 上翻到第 3 条(「其他开场 2」) */
function onAThirdGreeting() {
  click(next(render(props(A, 'a'))));
  click(next(render(props(A, 'a'))));
  const tree = render(props(A, 'a'));
  expect(greetingBox(tree).props.value).toBe('A-其他2');
  expect(hint(tree)).toBe('其他开场 2');
}

beforeEach(() => {
  hooks.slots = [];
});

describe('右栏开场白:换卡以后', () => {
  it('切到只有主开场白的卡:框里是它的主开场白,不是空的', () => {
    onAThirdGreeting();
    const tree = render(props(card({ name: 'B', first_mes: 'B 的开场白' }), 'b'));
    expect(greetingBox(tree).props.value).toBe('B 的开场白');
    expect(hint(tree)).toBe('主开场白');
    expect(hasDelete(tree)).toBe(false);
  });

  it('在框里打字改的是主开场白,发出去的数据里不会冒出空位(null 会让保存一直失败)', () => {
    onAThirdGreeting();
    const patches: Partial<TavernCard>[] = [];
    const B = card({ name: 'B', first_mes: 'B 的开场白' });
    type(greetingBox(render(props(B, 'b', (p) => patches.push(p)))), '你好');
    expect(patches).toEqual([{ first_mes: '你好' }]);
    expect(JSON.stringify(patches)).not.toContain('null');
  });

  it('切到只有 1 条其他开场白的卡:回到主开场白,打字不会悄悄多出一条', () => {
    onAThirdGreeting();
    const patches: Partial<TavernCard>[] = [];
    const B = card({ name: 'B', first_mes: 'B 的开场白', alternate_greetings: ['B-其他1'] });
    const tree = render(props(B, 'b', (p) => patches.push(p)));
    expect(greetingBox(tree).props.value).toBe('B 的开场白');
    type(greetingBox(tree), '你好');
    expect(patches).toEqual([{ first_mes: '你好' }]);
  });

  it('同一张卡在别处删了其他开场白(下标越界):框里显示最后一条,改的也是它', () => {
    onAThirdGreeting();
    const patches: Partial<TavernCard>[] = [];
    const fewer = { ...A, alternate_greetings: ['A-其他1'] };
    const tree = render(props(fewer, 'a', (p) => patches.push(p)));
    expect(greetingBox(tree).props.value).toBe('A-其他1');
    expect(hint(tree)).toBe('其他开场 1');
    type(greetingBox(tree), '改过');
    expect(patches).toEqual([{ alternate_greetings: ['改过'] }]);
  });

  it('同一张卡照常翻页,不会被归零', () => {
    onAThirdGreeting();
    const tree = render(props({ ...A, description: '改了描述' }, 'a'));
    expect(greetingBox(tree).props.value).toBe('A-其他2');
  });
});
