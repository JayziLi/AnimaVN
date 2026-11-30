import { describe, expect, it } from 'vitest';
import type { SceneAsset } from '../lib/api';
import type { ChatEntry } from '../lib/chatEntry';
import {
  SCENE,
  applySceneTag,
  cgFrameFor,
  cgsOf,
  initialScene,
  isCgOff,
  normalizeSceneConfig,
  sceneAtEnd,
  sceneMacros,
  sceneTagKind,
  type SceneState,
} from './scene';

let n = 0;
function asset(kind: SceneAsset['kind'], label: string, more: Partial<SceneAsset> = {}): SceneAsset {
  n += 1;
  return {
    id: `a${n}`,
    pack_id: 'p',
    kind,
    label,
    aliases: [],
    description: '',
    has_file: true,
    mime: 'image/png',
    size: 1,
    file_version: 1,
    focus_x: 50,
    bgm_id: null,
    sort: n,
    enabled: true,
    parent_id: null,
    ...more,
  };
}

const daily = asset('bgm', '日常');
const cozy = asset('bgm', '温馨');
const hut = asset('bg', '草庵', { bgm_id: daily.id });
const spring = asset('bg', '温泉');
const walk = asset('cg', '温泉散步', { bgm_id: cozy.id });
const nap = asset('cg', '同衾');
const laugh = asset('cg', '开心·大笑', { parent_id: walk.id });
const shy = asset('cg', '开心·害羞', { parent_id: walk.id, aliases: ['害羞'] });
const ASSETS = [daily, cozy, hut, spring, walk, nap, laugh, shy];

const apply = (state: SceneState, ...tags: [string, string][]) =>
  tags.reduce((s, [kind, label]) => applySceneTag(s, { kind, label }, ASSETS), state);

describe('CG state', () => {
  it('starts without a CG and only lists the set-ups, not the variants', () => {
    expect(initialScene(ASSETS)).toMatchObject({ bg: hut, bgm: daily, cg: null });
    expect(cgsOf(ASSETS).map((a) => a.label)).toEqual(['温泉散步', '同衾']);
  });

  it('shows and puts away a CG without touching the music', () => {
    // 旧数据里 CG 还挂着曲子:也不换
    const on = apply(initialScene(ASSETS), ['cg', '温泉散步']);
    expect(on).toMatchObject({ cg: walk, bgm: daily, bgmFrom: 'initial' });
    // 再写一次同一张:什么都不变
    expect(apply(on, ['cg', '温泉散步'])).toBe(on);
    const off = apply(apply(on, ['bgm', '温馨']), ['cg', '无']);
    expect(off).toMatchObject({ cg: null, bgm: cozy, bgmFrom: 'tag' });
  });

  it('keeps the CG when the scene changes, and ignores unknown names', () => {
    const s = apply(initialScene(ASSETS), ['cg', '同衾'], ['bg', '温泉']);
    expect(s).toMatchObject({ bg: spring, cg: nap });
    const none = apply(s, ['cg', '无']);
    expect(apply(none, ['cg', '不存在的CG']).cg).toBeNull();
    // 变体名不是 CG 名:点不到
    expect(apply(none, ['cg', '开心·大笑']).cg).toBeNull();
  });

  it('accepts a few ways of saying "no CG"', () => {
    for (const w of ['无', '无CG', 'none', ' OFF ', '不显示']) expect(isCgOff(w)).toBe(true);
    expect(isCgOff('同衾')).toBe(false);
  });
});

describe('cgFrameFor', () => {
  it('follows the face: the variant named after the expression, else the set-up itself', () => {
    expect(cgFrameFor(walk, ASSETS, '开心·大笑')).toBe(laugh);
    expect(cgFrameFor(walk, ASSETS, '害羞')).toBe(shy);
    expect(cgFrameFor(walk, ASSETS, '微笑')).toBe(walk);
    expect(cgFrameFor(walk, ASSETS, null)).toBe(walk);
  });

  it('falls back to a variant with a picture when the set-up has none', () => {
    const bare = { ...walk, has_file: false };
    expect(cgFrameFor(bare, ASSETS, '微笑')).toBe(laugh);
  });
});

describe('CG macros', () => {
  it('lists the CGs and writes the put-away tag with the current template', () => {
    const configs = {
      bg: SCENE.bg.defaults,
      bgm: SCENE.bgm.defaults,
      cg: { ...SCENE.cg.defaults, tagTemplate: '[CG={CG}]' },
    };
    const m = sceneMacros(configs, true, ASSETS, apply(initialScene(ASSETS), ['cg', '同衾']));
    expect(m.cgs).toBe('- 温泉散步\n- 同衾');
    expect(m.cg_tag).toBe('[CG=CG名]');
    expect(m.cg_off_tag).toBe('[CG=无]');
    expect(m.current_cg).toBe('同衾');
  });

  it('lists only the CGs the current form allows', () => {
    const configs = { bg: SCENE.bg.defaults, bgm: SCENE.bgm.defaults, cg: SCENE.cg.defaults };
    const state = apply(initialScene(ASSETS), ['cg', '同衾']);
    const some = sceneMacros(configs, true, ASSETS, state, (cg) => cg.label === '温泉散步');
    expect(some.cgs).toBe('- 温泉散步');
    expect(some.current_cg).toBe('(没有 CG，显示立绘和背景)');
    const none = sceneMacros(configs, true, ASSETS, state, () => false);
    expect(none.cgs).toBe('(现在不显示 CG，不要写 CG 标签)');
  });
});

describe('CG at the end of a chat', () => {
  const kinds = [sceneTagKind('bg', '<bg:{场景}>'), sceneTagKind('cg', '<cg:{CG}>')];
  const reply = (id: string, text: string): ChatEntry => ({
    id,
    role: 'assistant',
    swipes: [text],
    swipeIndex: 0,
    swipeInfo: [{ sendDate: '' }],
    overswipe: 'regenerate',
  });
  // 每条回复开头会收起上一条留下的 CG(2026-11-21):场面还在继续时,每条在第一句前面再写一次
  const chat = [reply('a', '<cg:同衾>「嗯」'), reply('b', '<cg:同衾><bg:温泉>「走吧」'), reply('c', '<cg:同衾>「到了」')];

  it('keeps the CG across scene changes', () => {
    expect(sceneAtEnd(chat, kinds, ASSETS)).toMatchObject({ bg: spring, cg: nap });
  });

  it('puts the CG left from before away once a reply has text without its own', () => {
    expect(sceneAtEnd([...chat, reply('d', '「回去吧」')], kinds, ASSETS)).toMatchObject({ bg: spring, cg: null });
    expect(sceneAtEnd([...chat, reply('d', '「回去吧」<cg:温泉散步>「嗯」')], kinds, ASSETS).cg).toBe(walk);
    // 还一个字都没有(在等回复):保持
    expect(sceneAtEnd([...chat, { ...reply('w', ''), streaming: true }], kinds, ASSETS).cg).toBe(nap);
    // CG 是 Jev 标的:不收,Jev 判第一句时会问现在这张还对不对得上
    const stats = { kinds: ['cg' as const], lines: 1, requests: 1, tokens: 0, maxMs: 0, failed: 0, notes: [] };
    const jev: ChatEntry = { ...reply('j', '「回去吧」'), swipeInfo: [{ sendDate: '', jev: stats }] };
    expect(sceneAtEnd([...chat, jev], kinds, ASSETS).cg).toBe(nap);
  });

  it('skips CGs the form there does not allow and puts the CG away on the way', () => {
    // 第 1 条起是 CG 不能出的形态:走到那里就收起,之后不带回
    const okUntil = (last: number) => (_cg: SceneAsset, i: number) => i <= last;
    expect(sceneAtEnd(chat, kinds, ASSETS, okUntil(0)).cg).toBeNull();
    // 第 1 条不能出:那条的标签不算、带过来的收起;第 2 条又能出了,它自己又写了才出
    const back = (_cg: SceneAsset, i: number) => i !== 1;
    expect(sceneAtEnd(chat.slice(0, 2), kinds, ASSETS, back).cg).toBeNull();
    expect(sceneAtEnd(chat, kinds, ASSETS, back).cg).toBe(nap);
    // 能出的形态里来了新的 CG 标签:照常出;不能出的那张不算
    const more = [...chat, reply('d', '<cg:温泉散步>「♡」')];
    expect(sceneAtEnd(more, kinds, ASSETS, back).cg).toBe(walk);
    // 不能出的那张不算,上一条留下的也照样收起
    expect(sceneAtEnd(more, kinds, ASSETS, (cg) => cg !== walk).cg).toBeNull();
  });

  it('follows the reply being written while the earlier replies are reused as they are', () => {
    // 生成中:前面几条是同一批对象,只有最后那条每段字换一个新对象
    const writing = (text: string): ChatEntry => ({ ...reply('w', text), streaming: true });
    expect(sceneAtEnd([...chat, writing('')], kinds, ASSETS)).toMatchObject({ bg: spring, cg: nap });
    expect(sceneAtEnd([...chat, writing('「去')], kinds, ASSETS)).toMatchObject({ bg: spring, cg: null });
    expect(sceneAtEnd([...chat, writing('「去哪」<cg:温泉散步>')], kinds, ASSETS).cg).toBe(walk);
    expect(sceneAtEnd([...chat, writing('「去哪」<bg:草庵>')], kinds, ASSETS)).toMatchObject({ bg: hut, bgm: daily, cg: null });
    // 前面一条改了(新对象):从那条起重算,后面没改的那条照样跟着新状态走
    const edited = [chat[0], reply('b', '「走吧」'), chat[2]];
    expect(sceneAtEnd(edited, kinds, ASSETS)).toMatchObject({ bg: hut, cg: nap });
    expect(sceneAtEnd(chat, kinds, ASSETS)).toMatchObject({ bg: spring, cg: nap });
  });
});

describe('CG instructions for the AI', () => {
  // 2026-11-21 起每条回复开头收起上一条的 CG:说明书里要告诉 AI 场面还在继续时第一句前再写一次
  const OLD = '- 插入一次以后 CG 会一直显示，直到换成别的或者写 {{cg_off_tag}}；场面还在继续时，中间只是说话、想事情，不用再写';

  it('the default tells the AI to write the CG again at the start of each reply', () => {
    const p = SCENE.cg.defaults.blockPrompt;
    expect(p).not.toContain(OLD);
    expect(p).toContain('每条回复开头 CG 会自动收起');
  });

  it('a saved copy of the old wording gets the new rule; other edits stay as they are', () => {
    const saved = `[CG 指令]
我自己改的开头
${OLD}
- 我自己加的一条`;
    const got = normalizeSceneConfig('cg', { blockPrompt: saved }).blockPrompt;
    expect(got).not.toContain(OLD);
    expect(got).toContain('我自己改的开头');
    expect(got).toContain('- 我自己加的一条');
    expect(got).toContain('每条回复开头 CG 会自动收起');
    const mine = '[CG 指令]\n全是我自己写的';
    expect(normalizeSceneConfig('cg', { blockPrompt: mine }).blockPrompt).toBe(mine);
    // 背景、音乐不碰
    expect(normalizeSceneConfig('bg', { blockPrompt: saved }).blockPrompt).toBe(saved);
  });
});
