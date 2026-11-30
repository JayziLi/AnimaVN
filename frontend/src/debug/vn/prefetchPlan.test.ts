import { describe, expect, it } from 'vitest';
import { asset, hit, sprite } from '../core/timeline.fixtures';
import type { LineState } from '../core/timeline';
import { sceneImageUrl, spriteImageUrl, type SceneAsset } from '../lib/api';
import { gateLists, prefetchTargets, type GateInput } from './prefetchPlan';

// 场景包:教室(带默认曲「晨曲」)、走廊、两首曲子、一张 CG「拥抱」和它的两张差分
const classroom = asset({ id: 'bg1', kind: 'bg', label: '教室', bgm_id: 'm1', data_sha: 'bg1' });
const hallway = asset({ id: 'bg2', kind: 'bg', label: '走廊', data_sha: 'bg2' });
const morning = asset({ id: 'm1', kind: 'bgm', label: '晨曲', data_sha: 'm1' });
const tense = asset({ id: 'm2', kind: 'bgm', label: '紧张', data_sha: 'm2' });
const hug = asset({ id: 'c1', kind: 'cg', label: '拥抱', data_sha: 'c1' });
const hugSmile = asset({ id: 'c1a', kind: 'cg', label: '开心', parent_id: 'c1', data_sha: 'c1a' });
const hugAngry = asset({ id: 'c1b', kind: 'cg', label: '生气', parent_id: 'c1', data_sha: 'c1b' });
const ASSETS: SceneAsset[] = [classroom, hallway, morning, tense, hug, hugSmile, hugAngry];

const url = (a: SceneAsset) => sceneImageUrl(a) as string;
const ALL_ON = { sprite: true, bg: true, bgm: true, cg: true };

describe('prefetchTargets:这条回复里点到的背景、曲子、CG 提前下', () => {
  const hits = [hit('bg', '教室', 0), hit('bgm', '紧张', 1), hit('cg', '拥抱', 2)];
  const anyCg = () => true;
  const urls = (sw: typeof ALL_ON, kind?: 'image' | 'bgm') =>
    prefetchTargets(hits, ASSETS, sw, anyCg)
      .filter((i) => !kind || i.kind === kind)
      .map((i) => i.url);

  it('全开着:背景、背景带的默认曲、点的曲子、CG 和它的差分都下', () => {
    expect(urls(ALL_ON)).toEqual([url(classroom), url(morning), url(tense), url(hug), url(hugSmile), url(hugAngry)]);
    expect(urls(ALL_ON, 'bgm')).toEqual([url(morning), url(tense)]);
  });

  it('关了音乐:点的曲子和背景带的默认曲都不下(永远不会响),背景图照下', () => {
    const sw = { ...ALL_ON, bgm: false };
    expect(urls(sw, 'bgm')).toEqual([]);
    expect(urls(sw, 'image')).toContain(url(classroom));
  });

  it('关了 CG:CG 和差分都不下', () => {
    const got = urls({ ...ALL_ON, cg: false });
    for (const a of [hug, hugSmile, hugAngry]) expect(got).not.toContain(url(a));
  });

  it('关了背景、开着音乐:背景图不下,它带的默认曲照下(剧情里照样会换到那首)', () => {
    const got = urls({ ...ALL_ON, bg: false });
    expect(got).not.toContain(url(classroom));
    expect(got).toContain(url(morning));
  });

  it('这句的形态里不能出的 CG 不下', () => {
    const got = prefetchTargets(hits, ASSETS, ALL_ON, () => false).map((i) => i.url);
    expect(got).not.toContain(url(hug));
  });
});

describe('gateLists:等待页等哪些图', () => {
  const calm = sprite('s1', '平静');
  const happy = sprite('s2', '开心');
  const angry = sprite('s3', '生气');
  const SPRITES = [calm, happy, angry];
  const sUrl = (s: typeof calm) => spriteImageUrl(s) as string;
  // 往后一句:换成开心、到了走廊、出了「拥抱」(显示开心那张差分)
  const next: LineState = {
    spriteLabel: '开心',
    shownLabel: '开心',
    form: null,
    scene: { bg: hallway, bgm: null, bgmFrom: null, cg: hug },
    cgFrame: hugSmile,
  };
  const input = (o: Partial<GateInput> = {}): GateInput => ({
    title: false,
    faces: [],
    now: { bg: url(classroom), sprite: sUrl(calm), cg: null },
    ahead: [next],
    sprites: SPRITES,
    sceneAssets: ASSETS,
    switches: ALL_ON,
    ...o,
  });
  const kinds = (items: { kind: string }[]) => new Set(items.map((i) => i.kind));
  const srcs = (items: { src: string }[]) => items.map((i) => i.src);

  it('全开着:眼下这句和往后几句的立绘、背景、CG 那一帧必须等,其余差分和整包尽量等', () => {
    const { must, nice } = gateLists(input());
    expect(srcs(must)).toEqual([url(classroom), sUrl(calm), sUrl(happy), url(hallway), url(hugSmile)]);
    expect(srcs(nice)).toContain(url(hugAngry));
    expect(srcs(nice)).toContain(sUrl(angry));
  });

  it('关了 CG:必须等、尽量等里都没有 CG', () => {
    const { must, nice } = gateLists(input({ switches: { ...ALL_ON, cg: false } }));
    expect(kinds(must).has('CG')).toBe(false);
    expect(kinds(nice).has('CG')).toBe(false);
  });

  it('关了立绘、封面没开:一张立绘都不等', () => {
    const { must, nice } = gateLists(input({ switches: { ...ALL_ON, sprite: false } }));
    expect(kinds(must).has('立绘')).toBe(false);
    expect(kinds(nice).has('立绘')).toBe(false);
  });

  it('关了立绘、封面开着:封面上站着的那张照样要等(封面不看开关)', () => {
    const { must } = gateLists(input({ title: true, switches: { ...ALL_ON, sprite: false } }));
    expect(srcs(must)).toContain(sUrl(calm));
  });

  it('关了背景、封面没开:游戏里不显示背景,必须等的里面没有背景', () => {
    const { must } = gateLists(input({ switches: { ...ALL_ON, bg: false } }));
    expect(kinds(must).has('背景')).toBe(false);
  });

  it('关了背景、封面开着:封面用的那张背景照样要等', () => {
    const { must } = gateLists(input({ title: true, switches: { ...ALL_ON, bg: false } }));
    expect(srcs(must)).toContain(url(classroom));
    expect(srcs(must)).not.toContain(url(hallway));
  });
});
