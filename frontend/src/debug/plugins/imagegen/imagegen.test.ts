import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatEntry, SwipeInfo, VnImageMark, VnImageNote } from '../../lib/chatEntry';
// 先加载登记处(它再加载各卡带),和内核加载的顺序一样
import { cartridge, extension } from '../cartridges';
import type { DrawerCardFacts } from '../../components/drawer/cardView';
import { navItems } from '../registry';
import { IMAGEGEN_PANEL, imagegenInUse } from './useImageGen';
import {
  anlasCost,
  artistsFor,
  drawModel,
  drawStyle,
  BUILTIN_STYLES,
  DEFAULT_CARD_PREFS,
  DEFAULT_IMAGEGEN_CONFIG,
  isFree,
  normalizeCardPrefs,
  normalizeImageGenConfig,
  sizeOf,
  snapSide,
  styleFor,
  UC_LIGHT,
  usesReference,
  withLook,
  withStyleLibrary,
} from './config';
import {
  addImage,
  blockedByCooldown,
  endOf,
  imagesOf,
  lastImageBefore,
  markAt,
  markInHistory,
  newShowLog,
  noteBefore,
  noteOf,
  patchImage,
  repliesSinceImage,
  withNote,
} from './marks';
import { blankSetup, type ImageSetup } from './setup';
import { createSetupWriter } from './useCardSetup';

const entry = (id: string, role: 'user' | 'assistant', images?: VnImageMark[], swipes = 1): ChatEntry => ({
  id,
  role,
  swipes: Array.from({ length: swipes }, () => 'x'),
  swipeIndex: swipes - 1,
  swipeInfo: Array.from({ length: swipes }, (_, i) =>
    i === swipes - 1 && images ? ({ sendDate: '', vn: { images } } as SwipeInfo) : ({ sendDate: '' } as SwipeInfo),
  ),
  overswipe: 'regenerate',
});

describe('每张卡的设置怎么写库(停手半秒、换卡不串)', () => {
  const setupOf = (name: string): ImageSetup => ({ ...blankSetup(), artists: name });
  const fakeWrites = () => {
    const writes: [string, unknown][] = [];
    const put = vi.fn(async (cardId: string, setup: ImageSetup) => {
      writes.push([cardId, setup.artists]);
    });
    return { writes, put };
  };

  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('停手半秒才写,连着改只写最后一次', async () => {
    const { writes, put } = fakeWrites();
    const w = createSetupWriter(put);
    w.schedule('星绘', setupOf('1'), vi.fn());
    await vi.advanceTimersByTimeAsync(400);
    w.schedule('星绘', setupOf('2'), vi.fn());
    await vi.advanceTimersByTimeAsync(400);
    expect(writes).toEqual([]);
    await vi.advanceTimersByTimeAsync(100);
    expect(writes).toEqual([['星绘', '2']]);
  });

  it('换卡时马上写掉上一张的:写到它自己头上,不丢、不串,定时器也不会再写一次', async () => {
    const { writes, put } = fakeWrites();
    const w = createSetupWriter(put);
    w.schedule('星绘', setupOf('星绘改的'), vi.fn());
    await w.flush();
    expect(writes).toEqual([['星绘', '星绘改的']]);
    await vi.advanceTimersByTimeAsync(1000);
    expect(writes).toHaveLength(1);
  });

  it('手上压着 A 卡的又来了 B 卡的(两处设置页各看一张):A 的先写掉,各写各的', async () => {
    const { writes, put } = fakeWrites();
    const w = createSetupWriter(put);
    w.schedule('星绘', setupOf('a'), vi.fn());
    w.schedule('香奈美', setupOf('b'), vi.fn());
    await vi.advanceTimersByTimeAsync(500);
    expect(writes).toEqual([
      ['星绘', 'a'],
      ['香奈美', 'b'],
    ]);
  });

  it('没东西要写时 flush 什么也不发(没选卡)', async () => {
    const { put } = fakeWrites();
    await createSetupWriter(put).flush();
    expect(put).not.toHaveBeenCalled();
  });

  it('按先后写;flush 等前面的写完才算完(读要排在写后面,不然读到写之前的旧值)', async () => {
    const order: string[] = [];
    let release = () => {};
    const put = vi.fn((_: string, setup: ImageSetup) => {
      order.push(`写 ${String(setup.artists)}`);
      return setup.artists === '1'
        ? new Promise<void>((resolve) => {
            release = () => {
              order.push('写完 1');
              resolve();
            };
          })
        : Promise.resolve();
    });
    const w = createSetupWriter(put);
    w.schedule('星绘', setupOf('1'), vi.fn());
    void w.flush();
    w.schedule('星绘', setupOf('2'), vi.fn());
    const read = w.flush().then(() => order.push('读'));
    await vi.advanceTimersByTimeAsync(0);
    expect(order).toEqual(['写 1']);
    release();
    await read;
    expect(order).toEqual(['写 1', '写完 1', '写 2', '读']);
  });

  it('写失败提示一声,后面的照写', async () => {
    const put = vi.fn(async (_: string, setup: ImageSetup) => {
      if (setup.artists === 'bad') throw new Error('选的画图连接不在了');
    });
    const report = vi.fn();
    const w = createSetupWriter(put);
    w.schedule('星绘', setupOf('bad'), report);
    await w.flush();
    expect(report).toHaveBeenCalledTimes(1);
    expect((report.mock.calls[0][0] as Error).message).toBe('选的画图连接不在了');
    w.schedule('星绘', setupOf('ok'), report);
    await w.flush();
    expect(put).toHaveBeenCalledTimes(2);
    expect(report).toHaveBeenCalledTimes(1);
  });
});

describe('生图卡带 · 设置', () => {
  it('库里没有时是默认值:V5 Curated、尺寸跟屏幕走、23 步、速写画风、自动出图开着、冷却 3', () => {
    const c = normalizeImageGenConfig(undefined);
    expect(c).toEqual(DEFAULT_IMAGEGEN_CONFIG);
    expect(c.model).toBe('nai-diffusion-5-curated');
    expect(c.styleId).toBe('fuzi_rella');
    expect(c.auto).toEqual({ enabled: true, cooldown: 3 });
    // 默认的画风是复制出来的,改了不会改到内置那份
    c.styles[0].tags = 'changed';
    expect(BUILTIN_STYLES[0].tags).not.toBe('changed');
  });

  it('不认识的值退回默认,数字压进范围', () => {
    const c = normalizeImageGenConfig({
      model: 'nai-diffusion-1',
      size: 'huge',
      steps: 99,
      scale: -3,
      styles: [{ id: 'a', name: 'A', tags: 't' }, { id: 'a', name: 'dup' }, { name: 'no id' }],
      styleId: 'gone',
      writer: { connectionId: '', thinking: 'max' },
      skills: { manual: '   ', auto: '自己写的' },
      auto: { enabled: false, cooldown: 100 },
      player: { gender: 'x' },
    });
    expect(c.model).toBe('nai-diffusion-5-curated');
    expect(normalizeImageGenConfig({ model: 'gpt-image-2' }).model).toBe('gpt-image-2');
    expect(c.size).toBe('screen');
    expect(c.steps).toBe(50);
    expect(c.scale).toBe(0);
    // 库里是第 1 版的画风:自己的留着,第 2 版新加的内置画风补在后面(第 1 版就有、删掉了的不补)
    expect(c.styles[2]).toEqual({ id: 'a', name: 'A', tags: 't', negative: '', artists: '' });
    expect(c.styles.map((s) => s.id)).toEqual(['yd_hiten', 'fuzi_rella', 'a']);
    // 选的画风不在了:换成默认的 fuzichoco + rella(补进来了)
    expect(c.styleId).toBe('fuzi_rella');
    expect(c.writer).toEqual({ connectionId: null, thinking: 'off' });
    expect(c.skills).toMatchObject({ manual: null, auto: '自己写的' });
    expect(c.auto).toEqual({ enabled: false, cooldown: 20 });
    expect(c.player.gender).toBe('male');
  });

  it('画风是这张卡自己选的(在 imagegen.setup 里),选的删掉了退回默认;长相那份不再带画风、画师串、不自动出图', () => {
    expect(normalizeCardPrefs(null)).toEqual(DEFAULT_CARD_PREFS);
    expect(styleFor(normalizeImageGenConfig({ styleId: 'anime' })).id).toBe('anime');
    expect(styleFor(normalizeImageGenConfig({ styleId: 'deleted' })).id).toBe('fuzi_rella');
    const old = normalizeCardPrefs({ look: 'silver hair', styleId: 'anime', artists: 'artist:foo', autoOff: true });
    expect(old.look).toBe('silver hair');
    expect(['styleId', 'artists', 'autoOff'].filter((k) => k in old)).toEqual([]);
  });

  it('全局那份只换画风库:库里别的老字段原样留着,卡的字段不写进去', () => {
    const stored = { model: 'old-model', auto: { enabled: false }, styleId: 'anime', styles: [], stylesVersion: 1 };
    const library = { styles: normalizeImageGenConfig(undefined).styles, stylesVersion: 4 };
    expect(withStyleLibrary(stored, library)).toEqual({ ...stored, ...library });
    expect(stored.styles).toEqual([]);
    // 库里没有、读到的不是对象:只写画风库
    expect(withStyleLibrary(null, library)).toEqual(library);
    expect(withStyleLibrary('乱的', library)).toEqual(library);
  });

  it('尺寸:分辨率预设 × 方向;跟屏幕走时竖屏用竖图;宽屏和 Normal 都在免费范围里', () => {
    const c = normalizeImageGenConfig(undefined);
    expect(c.res).toBe('wide');
    expect(sizeOf(c, 'screen', { width: 400, height: 800 })).toEqual({ w: 768, h: 1344 });
    expect(sizeOf(c, 'screen', { width: 1600, height: 900 })).toEqual({ w: 1344, h: 768 });
    expect(sizeOf({ ...c, res: 'normal' }, 'landscape', { width: 1, height: 1 })).toEqual({ w: 1216, h: 832 });
    for (const res of ['wide', 'normal'] as const) {
      for (const k of ['landscape', 'portrait', 'square'] as const) {
        const s = sizeOf({ ...c, res }, k, { width: 1, height: 1 });
        expect(isFree(s.w, s.h, 28)).toBe(true);
      }
    }
    // Wallpaper 没有方的:退成横的
    expect(sizeOf({ ...c, res: 'wallpaper' }, 'square', { width: 1, height: 1 })).toEqual({ w: 1920, h: 1088 });
    // 自定义:按方向把长边短边对调,方的取同样面积(对齐 64)
    const custom = { res: 'custom' as const, custom: { w: 768, h: 1344 } };
    expect(sizeOf(custom, 'landscape', { width: 1, height: 1 })).toEqual({ w: 1344, h: 768 });
    expect(sizeOf(custom, 'square', { width: 1, height: 1 })).toEqual({ w: 1024, h: 1024 });
    expect(snapSide(1000)).toBe(1024);
    expect(snapSide(9999)).toBe(2048);
    expect(isFree(1536, 1024, 23)).toBe(false);
    expect(isFree(1344, 768, 29)).toBe(false);
  });

  it('扣多少 Anlas 照网页的算法:Opus 免费范围是 0;V5 832×1216 23 步 26、V4.5 17', () => {
    expect(anlasCost({ model: 'nai-diffusion-5-curated', w: 832, h: 1216, steps: 23, opus: true })).toBe(0);
    expect(anlasCost({ model: 'nai-diffusion-5-curated', w: 832, h: 1216, steps: 23, opus: false })).toBe(26);
    // 10-09 Tablet 上 V5 1344×768 23 步实扣 26
    expect(anlasCost({ model: 'nai-diffusion-5-curated', w: 1344, h: 768, steps: 23, opus: false })).toBe(26);
    expect(anlasCost({ model: 'nai-diffusion-4-5-full', w: 832, h: 1216, steps: 23, opus: false })).toBe(17);
    expect(anlasCost({ model: 'nai-diffusion-4-5-full', w: 1536, h: 1024, steps: 23, opus: true })).toBeGreaterThan(0);
  });

  it('出图用的模型和画风:只画全年龄的卡换成 Curated;画风用这张卡选的', () => {
    const c = { ...normalizeImageGenConfig(undefined), model: 'nai-diffusion-4-5-full' };
    expect(drawModel(c, DEFAULT_CARD_PREFS)).toBe('nai-diffusion-4-5-full');
    expect(drawModel(c, { ...DEFAULT_CARD_PREFS, sfwOnly: true })).toBe('nai-diffusion-4-5-curated');
    expect(drawStyle({ ...c, styleId: 'yd_hiten' }, DEFAULT_CARD_PREFS).id).toBe('yd_hiten');
    expect(artistsFor(c, DEFAULT_CARD_PREFS)).toContain('fuzichoco');
  });

  it('旧设置搬过来:默认那串反向认成 Light 预设,改过的原样留着;质量词开关换成预设;没动过的旧内置画风换新', () => {
    const old = normalizeImageGenConfig({ uc: UC_LIGHT, quality: false, styles: [{ id: 'anime', name: '彩色动画', tags: 'flat color, cel shading, anime coloring' }] });
    expect(old.ucPreset).toBe('light');
    expect(old.uc).toBe('');
    expect(old.quality).toBe('none');
    expect(old.styles.find((s) => s.id === 'anime')).toEqual(BUILTIN_STYLES.find((s) => s.id === 'anime'));
    const mine = normalizeImageGenConfig({ uc: 'lowres, extra arms', styles: [{ id: 'anime', name: '我的', tags: 'x' }] });
    expect(mine.ucPreset).toBe('none');
    expect(mine.uc).toBe('lowres, extra arms');
    expect(mine.styles.find((s) => s.id === 'anime')?.name).toBe('我的');
    // 第 2、3 版加的去掉、第 4 版的补上
    expect(normalizeImageGenConfig({ styles: [{ id: 'painterly', name: 'p' }, { id: 'a', name: 'A' }], stylesVersion: 3 }).styles.map((s) => s.id)).toEqual(['yd_hiten', 'fuzi_rella', 'a']);
    // 存过一次(记了版本)以后删掉的新画风不会再补回来
    expect(normalizeImageGenConfig({ styles: [{ id: 'a', name: 'A' }], stylesVersion: 4 }).styles.map((s) => s.id)).toEqual(['a']);
    // 采样器换了噪声调度跟着默认;种子只收整数
    const c = normalizeImageGenConfig({ sampler: 'k_dpmpp_2m', seed: 1.5, scale: 15 });
    expect(c.noise).toBe('exponential');
    expect(c.seed).toBeNull();
    expect(c.scale).toBe(10);
  });

  it('参考图默认用立绘;上传的没有编号退回立绘;V4.5 和 V5 都用得上、关了就不用', () => {
    expect(DEFAULT_CARD_PREFS.ref).toEqual({ kind: 'sprite', id: null, sha: null, style: false, strength: 1 });
    expect(normalizeCardPrefs({ ref: { kind: 'upload', id: '' } }).ref.kind).toBe('sprite');
    expect(normalizeCardPrefs({ ref: { kind: 'upload', id: 'r1', sha: 'abc', style: true } }).ref).toEqual({
      kind: 'upload',
      id: 'r1',
      sha: 'abc',
      style: true,
      strength: 1,
    });
    expect(normalizeCardPrefs({ ref: { kind: 'off', id: 'x' } }).ref).toEqual({ kind: 'off', id: null, sha: null, style: false, strength: 1 });
    const v5 = normalizeImageGenConfig(undefined);
    const v45 = { ...v5, model: 'nai-diffusion-4-5-full' };
    // 11-30 用户:V5 也跟 V4.5 一样有立绘就带,不另设开关
    expect(usesReference(v5, DEFAULT_CARD_PREFS)).toBe(true);
    expect(usesReference({ ...v5, model: 'nai-diffusion-5-curated' }, DEFAULT_CARD_PREFS)).toBe(true);
    expect(usesReference(v45, DEFAULT_CARD_PREFS)).toBe(true);
    expect(usesReference({ ...v5, model: 'nai-diffusion-3' }, DEFAULT_CARD_PREFS)).toBe(false);
    expect(usesReference(v5, normalizeCardPrefs({ ref: { kind: 'off' } }))).toBe(false);
    expect(usesReference(v45, normalizeCardPrefs({ ref: { kind: 'off' } }))).toBe(false);
  });

  it('参考强度按卡存:默认 1,超出 0.3–1.0 夹回去,不是数字按 1', () => {
    expect(normalizeCardPrefs({ ref: { kind: 'sprite', strength: 0.6 } }).ref.strength).toBe(0.6);
    expect(normalizeCardPrefs({ ref: { kind: 'sprite', strength: 0.1 } }).ref.strength).toBe(0.3);
    expect(normalizeCardPrefs({ ref: { kind: 'sprite', strength: 3 } }).ref.strength).toBe(1);
    expect(normalizeCardPrefs({ ref: { kind: 'sprite', strength: '0.6' } }).ref.strength).toBe(1);
    expect(normalizeCardPrefs({ ref: { kind: 'sprite', strength: 0.6000000000000001 } }).ref.strength).toBe(0.6);
    // 上传的没传成退回立绘,强度照留
    expect(normalizeCardPrefs({ ref: { kind: 'upload', id: '', strength: 0.5 } }).ref).toMatchObject({ kind: 'sprite', strength: 0.5 });
  });

  it('镜头默认第一人称;不认识的值退回默认;长相那份里不存镜头', () => {
    expect(normalizeImageGenConfig(undefined).camera).toBe('pov');
    expect(normalizeImageGenConfig({ camera: 'auto' }).camera).toBe('auto');
    expect(normalizeImageGenConfig({ camera: 'fisheye' }).camera).toBe('pov');
    expect('camera' in normalizeCardPrefs({ camera: 'third' })).toBe(false);
  });

  it('画师串:这张卡填了用它的,没填跟画风;读卡写的外貌认不出角色名时留着原来的', () => {
    const c = normalizeImageGenConfig({ styles: [{ id: 'a', name: 'A', tags: '', negative: '', artists: 'artist:foo' }], styleId: 'a' });
    expect(artistsFor(c, DEFAULT_CARD_PREFS)).toBe('artist:foo');
    expect(artistsFor({ ...c, artists: 'artist:bar' }, DEFAULT_CARD_PREFS)).toBe('artist:bar');
    expect(artistsFor({ ...c, artists: '   ' }, DEFAULT_CARD_PREFS)).toBe('artist:foo');
    expect(normalizeImageGenConfig({ styles: [{ id: 'b', name: 'B' }] }).styles.find((x) => x.id === 'b')?.artists).toBe('');
    const prefs = { ...DEFAULT_CARD_PREFS, nameTag: 'keqing (genshin impact)', outfit: 'dress' };
    expect(withLook(prefs, { tags: 'purple hair', outfit: '', gender: 'female', name_tag: '' })).toEqual({
      ...prefs,
      look: 'purple hair',
    });
    expect(withLook(DEFAULT_CARD_PREFS, { tags: 'x', outfit: 'y', gender: 'male', name_tag: 'amiya (arknights)' })).toEqual(
      expect.objectContaining({ look: 'x', outfit: 'y', gender: 'male', nameTag: 'amiya (arknights)' }),
    );
  });
});

describe('生图卡带 · 图挂在消息上', () => {
  const m = (line: number, id: string, hidden?: boolean): VnImageMark => ({ line, id, sha: `sha-${id}`, ...(hidden ? { hidden } : {}) });

  it('只看句号:从画的那句显示到结束句(没写就是那一句);收起的那张不显示,更早的也不冒回来', () => {
    const e = entry('e', 'assistant', [{ ...m(5, 'b'), until: 8 }, { ...m(2, 'a', false), until: 4 }]);
    expect(markAt(e, 1)).toBeNull();
    expect(markAt(e, 2)?.id).toBe('a');
    expect(markAt(e, 4)?.id).toBe('a');
    expect(markAt(e, 5)?.id).toBe('b');
    expect(markAt(e, 8)?.id).toBe('b');
    expect(markAt(e, 9)).toBeNull();
    const hidden = patchImage(e, 0, 'b', (x) => ({ ...x, hidden: true }));
    expect(markAt(hidden, 8)).toBeNull();
    expect(markAt(hidden, 3)?.id).toBe('a');
    expect(endOf(m(5, 'x'))).toBe(5);
    expect(endOf({ ...m(5, 'x'), until: 2 })).toBe(5);
  });

  it('最少显示几句:从第一次看到的那句算(含那句);过了结束句也挂够', () => {
    const e = entry('e', 'assistant', [{ ...m(2, 'a'), until: 2 }]);
    const log = newShowLog();
    expect(markAt(e, 2, 3, log)?.id).toBe('a');
    expect(markAt(e, 3, 3, log)?.id).toBe('a');
    expect(markAt(e, 4, 3, log)?.id).toBe('a');
    expect(markAt(e, 5, 3, log)).toBeNull();
    // 以前看过的(读库来的、没在这次显示过):只按句号
    expect(markAt(e, 3, 3, newShowLog())).toBeNull();
  });

  it('这次新画好的:玩家读过它那句了也显示,从显示那句起算;有新画的换新的', () => {
    const log = newShowLog();
    const e = entry('e', 'assistant', [{ ...m(2, 'a'), until: 2 }, { ...m(10, 'old'), until: 20 }]);
    expect(markAt(e, 12, 3, log)?.id).toBe('old');
    log.drawn.set('a', 1);
    // 后画的 a 句号靠前也优先
    expect(markAt(e, 12, 3, log)?.id).toBe('a');
    expect(markAt(e, 14, 3, log)?.id).toBe('a');
    // 挂够了退回到还在结束句以内的那张
    expect(markAt(e, 15, 3, log)?.id).toBe('old');
    const f = addImage(e, 0, { line: 4, until: 4, id: 'b', sha: 's' });
    log.drawn.set('b', 2);
    expect(markAt(f, 15, 3, log)?.id).toBe('b');
    // 收起的那张之前的都不冒回来,之后的照常
    const g = patchImage(f, 0, 'b', (x) => ({ ...x, hidden: true }));
    expect(markAt(g, 16, 3, log)?.id).toBe('old');
    expect(markAt(patchImage(g, 0, 'old', (x) => ({ ...x, hidden: true })), 16, 3, log)).toBeNull();
  });

  it('历史里:每张从画的那句显示到结束句,至少挂够最少句数;后画的顶掉先画的', () => {
    const e = entry('e', 'assistant', [{ ...m(2, 'a'), until: 2 }, { ...m(10, 'b'), until: 12 }, m(11, 'c')]);
    expect(markInHistory(e, 1, 3)).toBeNull();
    expect(markInHistory(e, 4, 3)?.id).toBe('a');
    expect(markInHistory(e, 5, 3)).toBeNull();
    expect(markInHistory(e, 10, 3)?.id).toBe('b');
    expect(markInHistory(e, 11, 3)?.id).toBe('c');
    expect(markInHistory(e, 13, 3)?.id).toBe('c');
    expect(markInHistory(e, 14, 3)).toBeNull();
    expect(markInHistory(patchImage(e, 0, 'c', (x) => ({ ...x, hidden: true })), 12, 3)).toBeNull();
  });

  it('记号的增改', () => {
    const added = addImage(entry('f', 'assistant'), 0, { line: 4, until: 9, id: 'n', sha: 's' });
    expect(imagesOf(added)).toEqual([{ line: 4, until: 9, id: 'n', sha: 's' }]);
  });

  it('挂一张:只动那个分支,同一句的旧图被顶掉,别的记号原样留着', () => {
    const e = entry('e', 'assistant', undefined, 2);
    e.swipeInfo[1] = { sendDate: '', vn: { manual: [{ line: 0, item: 'x', label: 'x' }] } };
    const once = addImage(e, 1, m(3, 'a'));
    const twice = addImage(once, 1, m(3, 'b'));
    expect(imagesOf(twice, 1).map((x) => x.id)).toEqual(['b']);
    expect(twice.swipeInfo[1].vn?.manual).toHaveLength(1);
    expect(twice.swipeInfo[0]).toEqual(e.swipeInfo[0]);
    expect(e.swipeInfo[1].vn?.images).toBeUndefined();
  });

  it('格式不对的记号不算', () => {
    const e = entry('e', 'assistant', [{ line: 'x' } as unknown as VnImageMark, m(1, 'ok')]);
    expect(imagesOf(e).map((x) => x.id)).toEqual(['ok']);
  });

  it('冷却:上一张在几条回复以前;中间至少隔 cooldown 条,重要度 3 不挡', () => {
    const es = [
      entry('a1', 'assistant', [m(0, 'x')]),
      entry('u1', 'user'),
      entry('a2', 'assistant'),
      entry('u2', 'user'),
      entry('a3', 'assistant'),
    ];
    expect(repliesSinceImage(es, 4)).toBe(2);
    expect(repliesSinceImage(es, 2)).toBe(1);
    expect(repliesSinceImage([entry('a', 'assistant')], 1)).toBeNull();
    // 上一张画的是什么:最近那条有图的回复里句号最靠后的那张
    const two = [entry('b1', 'assistant', [m(9, 'late'), m(2, 'early')]), entry('u', 'user'), entry('b2', 'assistant')];
    expect(lastImageBefore(two, 2)?.id).toBe('late');
    expect(lastImageBefore(two, 0)).toBeNull();
    expect(blockedByCooldown(2, 3, 2)).toBe(true);
    expect(blockedByCooldown(3, 3, 2)).toBe(true);
    expect(blockedByCooldown(4, 3, 2)).toBe(false);
    expect(blockedByCooldown(1, 3, 3)).toBe(false);
    expect(blockedByCooldown(null, 3, 1)).toBe(false);
  });

  it('状态笔记:记在那个分支上,图和别的记号不动;画下一张时拿前面最近那条记下的', () => {
    const note = (story: string): VnImageNote => ({
      place: '客厅',
      people: [{ who: 'Mira', look: 'blue hair', clothes: 'barefoot', notes: '' }],
      story,
    });
    const e = entry('a1', 'assistant', [m(2, 'img')], 2);
    const noted = withNote(e, 1, note('涂指甲'));
    expect(noteOf(noted)?.story).toBe('涂指甲');
    expect(imagesOf(noted).map((x) => x.id)).toEqual(['img']);
    expect(noteOf(noted, 0)).toBeNull();
    expect(noteOf(e)).toBeNull();
    // 格式不对的不算
    const bad = withNote(e, 1, { place: 'x' } as unknown as VnImageNote);
    expect(noteOf(bad)).toBeNull();
    const es = [withNote(entry('b1', 'assistant'), 0, note('第一段')), entry('u1', 'user'), entry('b2', 'assistant'), entry('u2', 'user'), entry('b3', 'assistant')];
    // 第二条没记成:往前找到第一条的
    expect(noteBefore(es, 4)?.story).toBe('第一段');
    expect(noteBefore(es, 0)).toBeNull();
  });
});

describe('生图卡带 · 登记', () => {
  it('内核要到的插图扩展点就是它;插件抽屉角色组里「AI 生图 BETA」排在外语后面', () => {
    expect(cartridge('imagegen')?.name).toBe('AI 生图');
    expect(extension('useIllustrations')).toBe(cartridge('imagegen')?.useIllustrations);
    const ids = navItems(IMAGEGEN_PANEL).map((p) => p.id);
    expect(ids.indexOf('imagegen')).toBe(ids.indexOf('lang') + 1);
    expect(IMAGEGEN_PANEL).toMatchObject({ title: 'AI 生图', group: 'role', power: 'illustrations' });
  });

  it('这张卡在不在用:它自己那份里写了长相或角色名', () => {
    const card = (prefs: DrawerCardFacts['prefs']) => ({ prefs }) as DrawerCardFacts;
    expect(imagegenInUse(card({}))).toBe(false);
    expect(imagegenInUse(card({ 'plugin.imagegen': { look: '  ' } }))).toBe(false);
    expect(imagegenInUse(card({ 'plugin.imagegen': { look: 'long hair' } }))).toBe(true);
    expect(imagegenInUse(card({ 'plugin.imagegen': { nameTag: 'keqing (genshin impact)' } }))).toBe(true);
  });
});
