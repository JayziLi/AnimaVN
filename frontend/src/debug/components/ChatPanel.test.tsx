import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AssemblyResult } from '../lib/assembler';
import type { ChatEntry } from '../lib/chatEntry';
import { DEFAULT_CHAT_SETTINGS } from '../lib/chatSettings';
import { EMPTY_MACRO_CONTEXT } from '../lib/macros';
import { ChatPanel } from './ChatPanel';

/**
 * 「编辑框已经开着」这种状态,服务端渲染一次是画不出来的(编辑态是点出来的)。
 * 这里把 react 的 useState 包一层:要的时候,把接下来第一个初值是 false 的状态(就是 MessageRow 的「正在编辑」)
 * 换成 force.editing 给的值(开始编辑那一刻停在哪个分支、一共几个、那一版的字),模拟玩家先点开了编辑框
 * (所以这几个用例只放一条消息)。其余状态原样交给 React,不打开时这一层什么都不做
 */
const force = vi.hoisted(() => ({ editing: undefined as unknown }));
vi.mock('react', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react')>();
  return {
    ...actual,
    useState: (init: unknown) => {
      if (force.editing !== undefined && init === false) {
        const at = force.editing;
        force.editing = undefined;
        return actual.useState(at);
      }
      return actual.useState(init);
    },
  };
});

/** 在这条回复现在停着的分支上点了「编辑」 */
const editFrom = (e: ChatEntry) => ({
  index: e.swipeIndex,
  count: e.swipes.length,
  text: e.swipes[e.swipeIndex],
});

const snap = { messages: [] } as unknown as AssemblyResult;
const PREVIEW = {
  messages: [],
  budget: { firstKeptHistoryIndex: null, droppedCount: 0, droppedTokens: 0 },
  danglingIdentifiers: [],
} as unknown as AssemblyResult;

const user: ChatEntry = {
  id: 'u1',
  role: 'user',
  swipes: ['你好'],
  swipeIndex: 0,
  swipeInfo: [{ sendDate: '1' }],
  overswipe: 'regenerate',
};

/** 最后一条角色回复:两个分支,停在最后一个(› 再点就是真生成) */
const reply = (o: Partial<ChatEntry> = {}): ChatEntry => ({
  id: 'a1',
  role: 'assistant',
  swipes: ['旧的回复', '第二版'],
  swipeIndex: 1,
  swipeInfo: [
    { sendDate: '2', snapshot: snap, snapshotHash: 'h1' },
    { sendDate: '3', snapshot: snap, snapshotHash: 'h1' },
  ],
  overswipe: 'regenerate',
  ...o,
});

const noop = () => {};
const render = (o: { entries: ChatEntry[]; loading?: boolean; sending?: boolean }) =>
  renderToStaticMarkup(
    <ChatPanel
      entries={o.entries}
      settings={DEFAULT_CHAT_SETTINGS}
      macros={EMPTY_MACRO_CONTEXT}
      chatKey="c1"
      charName="星绘"
      userName="我"
      userAvatar=""
      charAvatar={null}
      sending={o.sending ?? false}
      error={null}
      preview={PREVIEW}
      ready
      loading={o.loading ?? false}
      version="test"
      activeConnection={null}
      cardCount={1}
      onPickCharacter={noop}
      tainted
      onOpenConnections={noop}
      onSend={noop}
      onStop={noop}
      onEdit={noop}
      onDelete={noop}
      onSwipe={noop}
      onBranch={noop}
      onInspect={noop}
      onInspectSwipe={noop}
      onReset={noop}
      onRegenerate={noop}
    />,
  );

/** 某颗按钮的开标签(按按钮上的字找) */
const buttonTag = (html: string, label: string): string => {
  const at = html.indexOf(label);
  expect(at, `找不到「${label}」`).toBeGreaterThan(-1);
  const start = html.lastIndexOf('<button', at);
  return html.slice(start, html.indexOf('>', start) + 1);
};

beforeEach(() => {
  vi.stubGlobal('window', {
    matchMedia: () => ({ matches: false, addEventListener: noop, removeEventListener: noop }),
    localStorage: { getItem: () => null, setItem: noop, removeItem: noop },
  });
});
afterEach(() => {
  force.editing = undefined;
  vi.unstubAllGlobals();
});

describe('切对话还在读的时候', () => {
  it('「重新生成」和最后一条的 ‹ › 都点不了(不然回复会生成到旧对话上,读完就被换掉)', () => {
    const html = render({ entries: [user, reply()], loading: true });
    expect(html).toContain('读取对话');
    expect(buttonTag(html, '重新生成</span>')).toContain('disabled');
    expect(buttonTag(html, '›')).toContain('disabled');
    expect(buttonTag(html, '‹')).toContain('disabled');
  });

  it('读完了照常能点', () => {
    const html = render({ entries: [user, reply()], loading: false });
    expect(buttonTag(html, '重新生成</span>')).not.toContain('disabled');
    expect(buttonTag(html, '›')).not.toContain('disabled');
    expect(buttonTag(html, '‹')).not.toContain('disabled');
  });
});

describe('编辑框开着时这条开始重新生成', () => {
  it('对照:没在生成时,编辑框照常开着', () => {
    force.editing = editFrom(reply());
    const html = render({ entries: [reply()] });
    expect(html).toContain('chat-edit');
  });

  it('编辑框收起来:旧草稿不会被 ✓ 写进新分支,删除也删不到正在写的那一版', () => {
    force.editing = editFrom(reply());
    const streaming = reply({
      swipes: ['旧的回复', '第二版', ''],
      swipeIndex: 2,
      swipeInfo: [...reply().swipeInfo, { sendDate: '4', snapshot: snap, snapshotHash: 'h1' }],
      streaming: true,
    });
    const html = render({ entries: [streaming], sending: true });
    expect(html).not.toContain('chat-edit');
    expect(html).not.toContain('确认');
    expect(html).not.toContain('删除分支');
    expect(html).toContain('等待首字');
  });

  it('「继续生成」接着写同一个分支、首字还没来:编辑框也收起来', () => {
    force.editing = editFrom(reply());
    const html = render({ entries: [reply({ streaming: true })], sending: true });
    expect(html).not.toContain('chat-edit');
    expect(html).not.toContain('删除分支');
  });
});

/**
 * 编辑框开着时点了顶栏「视觉小说」:三栏被冻住(Frozen),这一行不跟着重画,编辑框和草稿都留着。
 * 在游戏里重来 / 翻版本 / 删分支 / 改字,退出游戏解冻那一次才画到,那时已经不在流式了
 */
describe('编辑框开着时这条在视觉小说里变了(退出游戏才看到)', () => {
  it('重来写完了、多出一个分支:编辑框收起来,旧草稿不会被 ✓ 写进刚生成的那一版', () => {
    force.editing = editFrom(reply());
    const regenerated = reply({
      swipes: ['旧的回复', '第二版', '刚生成的'],
      swipeIndex: 2,
      swipeInfo: [...reply().swipeInfo, { sendDate: '4', snapshot: snap, snapshotHash: 'h1' }],
    });
    const html = render({ entries: [regenerated] });
    expect(html).not.toContain('chat-edit');
    expect(html).not.toContain('确认');
    expect(html).toContain('刚生成的');
  });

  it('翻到了别的版本:编辑框收起来,草稿不会写进另一个版本', () => {
    force.editing = editFrom(reply());
    const html = render({ entries: [reply({ swipeIndex: 0 })] });
    expect(html).not.toContain('chat-edit');
    expect(html).toContain('旧的回复');
  });

  it('删掉了一个分支:编辑框收起来', () => {
    force.editing = editFrom(reply());
    const dropped = reply({ swipes: ['第二版'], swipeIndex: 0, swipeInfo: [reply().swipeInfo[1]] });
    const html = render({ entries: [dropped] });
    expect(html).not.toContain('chat-edit');
  });

  it('同一版在游戏历史里改过字:编辑框收起来,旧草稿不会盖掉刚改好的', () => {
    force.editing = editFrom(reply());
    const html = render({ entries: [reply({ swipes: ['旧的回复', '在游戏里改过的'] })] });
    expect(html).not.toContain('chat-edit');
    expect(html).toContain('在游戏里改过的');
  });

  it('翻走又翻回原来那一版:编辑框照常开着(草稿就是这一版的字)', () => {
    force.editing = editFrom(reply());
    const html = render({ entries: [reply()] });
    expect(html).toContain('chat-edit');
  });
});
