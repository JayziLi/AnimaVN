import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { DebugConnection } from '../lib/api';
import { ConnectionsDrawer } from './ConnectionsDrawer';

/**
 * 前端测试跑在 node 里,没有 DOM。这里把 React 的几个 hook 换成假的,把组件当普通函数跑:
 * 状态按调用顺序存在 slots 里、跨渲染保留;effect 在渲染完以后、依赖变了才跑。
 * 三栏版(game)返回的是 <ConnectionsGame ...>,直接从它的 props 拿 onForm / onSendTest 来调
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
    useCallback(fn: unknown) {
      cursor++;
      return fn;
    },
  };
});

vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: fake.useState,
  useRef: fake.useRef,
  useEffect: fake.useEffect,
  useCallback: fake.useCallback,
}));

const saved: DebugConnection = {
  id: 'c1',
  name: '旧中转',
  api_type: 'openai_compatible',
  base_url: 'https://old-relay.example/v1',
  model: 'old-model',
  has_api_key: true,
  is_active: true,
  stream: true,
  thinking: null,
  cached_models: [],
  cached_models_at: null,
};

const api = vi.hoisted(() => ({
  listConnections: vi.fn(),
  testConnectionMessage: vi.fn(),
  pingConnection: vi.fn(),
  previewConnectionModels: vi.fn(),
}));
vi.mock('../lib/api', () => ({ debugApi: api }));
vi.mock('../vn/ui/confirm', () => ({ useConfirm: () => async () => true }));

type El = ReactElement<Record<string, any>>;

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

const settle = async () => {
  for (let n = 0; n < 10; n++) await Promise.resolve();
};

/** 打开连接页,等它把库里那条连接装进表单 */
async function open(game: boolean) {
  fake.reset();
  let tree: El | null = null;
  const render = () => {
    for (let n = 0; n < 5; n++) {
      fake.begin();
      tree = ConnectionsDrawer({
        connections: [saved],
        notify: () => {},
        onClose: () => {},
        onChanged: () => {},
        game,
      }) as El;
      if (!fake.flush()) break;
    }
  };
  render();
  await settle();
  render();
  return {
    tree: () => tree!,
    render,
    sendButton: () => findAll(tree, (el) => el.type === 'button' && textOf(el).includes('发送测试消息'))[0],
  };
}

beforeEach(() => {
  api.listConnections.mockReset().mockResolvedValue([saved]);
  api.testConnectionMessage.mockReset().mockResolvedValue({ reply: '你好' });
  api.pingConnection.mockReset();
  api.previewConnectionModels.mockReset();
});

describe('ConnectionsDrawer 发送测试消息', () => {
  it('三栏版:地址改了没保存,就算有人调到 onSendTest 也不拿库里的旧配置去发', async () => {
    const page = await open(true);
    expect(page.tree().props.dirty).toBe(false);
    page.tree().props.onForm({ base_url: 'https://new-relay.example/v1', model: 'new-model' });
    page.render();
    expect(page.tree().props.dirty).toBe(true);
    await page.tree().props.onSendTest();
    await settle();
    expect(api.testConnectionMessage).not.toHaveBeenCalled();
  });

  it('三栏版:没改动时照常发', async () => {
    const page = await open(true);
    await page.tree().props.onSendTest();
    await settle();
    expect(api.testConnectionMessage).toHaveBeenCalledWith('c1', expect.any(String));
  });

  it('单栏抽屉:改了没保存,「发送测试消息」灰掉并提示先保存', async () => {
    const page = await open(false);
    expect(page.sendButton().props.disabled).toBe(false);
    expect(textOf(page.tree())).not.toContain('先保存改动');
    // 改 Base URL:找到值是旧地址的那个输入框
    const url = findAll(page.tree(), (el) => el.type === 'input' && el.props.value === saved.base_url)[0];
    url.props.onChange({ target: { value: 'https://new-relay.example/v1' } });
    page.render();
    expect(page.sendButton().props.disabled).toBe(true);
    expect(textOf(page.tree())).toContain('先保存改动,再发测试消息');
  });
});
