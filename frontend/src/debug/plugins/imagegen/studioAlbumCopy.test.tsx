/**
 * 卡编辑器「AI 生成」那一栏右边提示词的「复制」:手机用局域网 http 打开时浏览器没有剪贴板,要给出「复制失败」。
 * 用迷你 hooks 运行时(miniHooks.testkit.ts)直接调 StudioAlbum,在它返回的元素树里找「复制」按钮点。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { GeneratedImage } from './api';
import { DEFAULT_CARD_PREFS, DEFAULT_IMAGEGEN_CONFIG } from './config';
import { findElements, flush, Host } from './miniHooks.testkit';
import { StudioAlbum } from './StudioAlbum';
import type { ImageGenStore } from './useImageGen';

// react 的几个 hooks 换成迷你运行时,别的照用真的
vi.mock('react', async (importOriginal) => {
  const { miniHooks } = await import('./miniHooks.testkit');
  return { ...(await importOriginal<typeof import('react')>()), ...miniHooks };
});

const image: GeneratedImage = {
  id: 'g1',
  sha: 'sha-g1',
  card_id: 'kq',
  chat_id: 'c1',
  entry_id: 'e1',
  swipe: 0,
  line: 0,
  trigger: 'manual',
  title: '夜里的天台',
  description: '',
  picture: {},
  prompt: '1girl, night',
  negative: '',
  chars: [],
  params: {},
  ms: 4321,
  kept_asset_id: null,
  created_at: '2026-10-13T18:30:00',
};

const notify = vi.fn();
const store = {
  album: [image],
  albumError: null,
  reloadAlbum: async () => {},
  config: DEFAULT_IMAGEGEN_CONFIG,
  changeConfig: () => {},
  prefs: DEFAULT_CARD_PREFS,
  keep: async () => null,
  removeImage: async () => false,
  notify,
} as unknown as ImageGenStore;

const album = () => new Host(() => StudioAlbum({ store, cardId: 'kq', cardName: '刻晴', kept: null, openSettings: () => {} }));
const copyButton = (h: Host<unknown>) => findElements(h.out, (p) => p.className === 'st-link')[0];

beforeEach(() => {
  notify.mockClear();
  vi.stubGlobal('window', { setTimeout: () => 0, clearTimeout: () => {} });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('「AI 生成」那一栏复制提示词', () => {
  it('手机用局域网 http 打开(浏览器没有剪贴板):点「复制」不抛错,提示「复制失败」', async () => {
    vi.stubGlobal('navigator', {});
    const h = album();
    h.render();
    const btn = copyButton(h);
    expect(btn.children).toBe('复制');
    expect(() => (btn.onClick as () => void)()).not.toThrow();
    await flush();
    expect(notify).toHaveBeenCalledWith('error', '复制失败:浏览器不让读写剪贴板,手动选中复制吧');
  });

  it('有剪贴板:写进去,按钮变「已复制」', async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const h = album();
    h.render();
    (copyButton(h).onClick as () => void)();
    await flush();
    h.render();
    expect(writeText).toHaveBeenCalledWith('1girl, night');
    expect(copyButton(h).children).toBe('已复制');
    expect(notify).not.toHaveBeenCalled();
  });
});
