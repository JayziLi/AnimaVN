import type { ReactElement, ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DebugPersona } from '../lib/api';
import { PersonaDrawer } from './PersonaDrawer';

/**
 * 前端测试跑在 node 里,没有 DOM。这里把 React 的几个 hook 换成假的,把组件当普通函数跑:
 * 状态按调用顺序存在 slots 里、跨渲染保留;effect 在渲染完以后、依赖变了才跑。
 * 点按钮 = 在返回的元素树里找到它,直接调它的 onClick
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
    useEffect(fn: () => unknown, deps?: unknown[]) {
      const k = cursor++;
      const first = !(k in slots);
      const prev = slots[k] as unknown[] | undefined;
      if (first || !deps || !prev || deps.some((d, j) => !Object.is(d, prev[j]))) {
        slots[k] = deps;
        pending.push(() => void fn());
      }
    },
    useCallback(fn: unknown) {
      cursor++;
      return fn;
    },
  };
});

vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: fake.useState,
  useEffect: fake.useEffect,
  useCallback: fake.useCallback,
}));

const stored: DebugPersona = {
  id: 'p1',
  name: '旅行者',
  description: '数据库里的旧描述',
  avatar: null,
  is_active: true,
  created_at: '2026-11-01T00:00:00Z',
};

vi.mock('../lib/api', () => ({
  debugApi: { listPersonas: vi.fn(async () => [stored]) },
}));

type El = ReactElement<Record<string, any>>;

/** 元素树里所有满足条件的元素 */
function findAll(node: ReactNode, ok: (el: El) => boolean, out: El[] = []): El[] {
  if (Array.isArray(node)) {
    for (const n of node) findAll(n, ok, out);
    return out;
  }
  if (!node || typeof node !== 'object' || !('props' in node)) return out;
  const el = node as El;
  if (ok(el)) out.push(el);
  findAll(el.props.children as ReactNode, ok, out);
  return out;
}

const textOf = (node: ReactNode): string =>
  Array.isArray(node)
    ? node.map(textOf).join('')
    : typeof node === 'string' || typeof node === 'number'
      ? String(node)
      : node && typeof node === 'object' && 'props' in node
        ? textOf((node as El).props.children as ReactNode)
        : '';

const confirmSpy = vi.fn(() => false);

beforeEach(() => {
  confirmSpy.mockReset();
  vi.stubGlobal('window', { confirm: confirmSpy });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

/** 打开人设面板,等它把当前启用的人设装进表单 */
async function open() {
  fake.reset();
  let tree: El | null = null;
  const render = () => {
    for (let n = 0; n < 5; n++) {
      fake.begin();
      tree = PersonaDrawer({
        notify: () => {},
        onClose: () => {},
        onChanged: () => {},
        onPickAvatar: () => {},
        bindings: { default: null, cards: {} },
        onChangeBindings: () => {},
        card: null,
        cardNames: new Map(),
      }) as El;
      if (!fake.flush()) break;
    }
  };
  render();
  // reload() 是异步的:等它回来再渲染
  for (let n = 0; n < 5; n++) await Promise.resolve();
  render();
  const textarea = () => findAll(tree, (el) => el.type === 'textarea')[0];
  const button = (label: string) => findAll(tree, (el) => el.type === 'button' && textOf(el).trim() === label)[0];
  return {
    textarea,
    formTitle: () => textOf(findAll(tree, (el) => el.props.className === 'persona-form')[0]),
    type(text: string) {
      textarea().props.onChange({ target: { value: text } });
      render();
    },
    click(label: string) {
      button(label).props.onClick();
      render();
    },
  };
}

describe('PersonaDrawer 玩家人设面板', () => {
  it('改了描述没保存就点「＋ 新建人设」:先问一句,选不放弃就留着刚写的字', async () => {
    const panel = await open();
    expect(panel.textarea().props.value).toBe('数据库里的旧描述');
    panel.type('我刚写的一大段新描述');
    confirmSpy.mockReturnValue(false);
    panel.click('＋ 新建人设');
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(panel.textarea().props.value).toBe('我刚写的一大段新描述');
    expect(panel.formTitle()).not.toContain('新建人设 · NEW');
  });

  it('选放弃才进空的新建表单', async () => {
    const panel = await open();
    panel.type('我刚写的一大段新描述');
    confirmSpy.mockReturnValue(true);
    panel.click('＋ 新建人设');
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(panel.textarea().props.value).toBe('');
    expect(panel.formTitle()).toContain('新建人设 · NEW');
  });

  it('新建表单填了一半再点一次「＋ 新建人设」,也先问', async () => {
    const panel = await open();
    panel.click('＋ 新建人设');
    panel.type('新人设填了一半');
    confirmSpy.mockReturnValue(false);
    panel.click('＋ 新建人设');
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(panel.textarea().props.value).toBe('新人设填了一半');
  });

  it('没改动时点新建,不弹框', async () => {
    const panel = await open();
    panel.click('＋ 新建人设');
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(panel.formTitle()).toContain('新建人设 · NEW');
  });
});
