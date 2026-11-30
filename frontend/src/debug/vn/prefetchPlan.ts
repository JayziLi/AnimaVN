/**
 * 提前下哪些素材(从 VNScreen 拆出来的纯逻辑,好测):
 * - 素材等待页:封面和接下来几句要用的图到齐才露画面,其余的最多等 4 秒(assetGate.ts)
 * - 当前这条回复里点到的背景、曲子、CG 先下好,翻到那一句时直接切
 */

import type { LineState } from '../core/timeline';
import { sceneImageUrl, spriteImageUrl, type PackSprite, type SceneAsset } from '../lib/api';
import { resolveByLabel } from '../plugins/common';
import { backgroundsOf, bgmsOf, cgsOf, cgVariantsOf } from '../plugins/scene';
import type { PluginSwitches } from '../plugins/switches';
import type { GateItem } from './assetGate';
import type { TagHit } from './script';
import { spriteForMood, type TitleMood } from './titleArt';

/** 封面一露出来就看得到的表情(待机):进封面前必须下好 */
const TITLE_FIRST: TitleMood[] = ['idle'];
/** 悬停菜单、点一下才换的表情:排在「尽量等」的最前面,封面上没下好时先留着旧表情 */
const TITLE_LATER: TitleMood[] = ['continue', 'new', 'load', 'config', 'exit', 'poke'];

export interface GateInput {
  /** 封面开着 */
  title: boolean;
  /** 封面左边的头像圈(几 KB 一个,排最前);封面没开时给空的 */
  faces: readonly string[];
  /** 眼下这一句的背景、表情和 CG */
  now: { bg: string | null; sprite: string | null; cg: string | null };
  /** 往后几句的画面(时间线里读好的:表情形态换算过、CG 过了形态门、那一帧挑好了) */
  ahead: readonly LineState[];
  /** 这个包的全部表情 */
  sprites: readonly PackSprite[];
  sceneAssets: readonly SceneAsset[];
  /** 插件开关:关掉的那一路游戏里不显示 */
  switches: Pick<PluginSwitches, 'sprite' | 'bg' | 'cg'>;
}

/**
 * 等待页的两张单子:must 到齐才露画面,nice 最多等 4 秒。
 * 插件开关关掉的那一路游戏里不显示,不等它(手机走流量时关掉省的就是这些);封面不看开关,
 * 封面开着时它用的背景、立绘照等
 */
export function gateLists(o: GateInput): { must: GateItem[]; nice: GateItem[] } {
  const { sprite: spriteOn, bg: bgOn, cg: cgOn } = o.switches;
  const must = new Map<string, GateItem>();
  const nice = new Map<string, GateItem>();
  const add = (to: Map<string, GateItem>, src: string | null | undefined, kind: string) => {
    if (src && !must.has(src) && !to.has(src)) to.set(src, { src, kind });
  };
  const spriteSrc = (s: PackSprite | null | undefined) => (s ? spriteImageUrl(s) : null);
  for (const f of o.faces) add(must, f, '头像');
  if (bgOn || o.title) add(must, o.now.bg, '背景');
  if (spriteOn || o.title) add(must, o.now.sprite, '立绘');
  add(must, o.now.cg, 'CG');
  // 往后几句:只等这句显示的那一帧;同一张构图的其余差分换表情时才用,在「尽量等」里
  for (const st of o.ahead) {
    if (spriteOn) add(must, spriteSrc(o.sprites.find((s) => s.label === st.shownLabel)), '立绘');
    if (bgOn) add(must, st.scene.bg ? sceneImageUrl(st.scene.bg) : null, '背景');
    if (!cgOn) continue;
    add(must, st.cgFrame ? sceneImageUrl(st.cgFrame) : null, 'CG');
    for (const v of st.scene.cg ? cgVariantsOf(o.sceneAssets, st.scene.cg.id) : []) add(nice, sceneImageUrl(v), 'CG');
  }
  // 封面第一眼就看得到的表情;悬停、点一下才换的排在「尽量等」最前面
  if (o.title) {
    for (const mood of TITLE_FIRST) add(must, spriteSrc(spriteForMood(o.sprites, mood)), '立绘');
    for (const mood of TITLE_LATER) add(nice, spriteSrc(spriteForMood(o.sprites, mood)), '立绘');
  }
  // 其余的:这个包的全部表情、场景包里的全部背景(设置页的横幅从里面挑一张,开关关着也留着当预热)
  if (spriteOn) for (const s of o.sprites) add(nice, spriteSrc(s), '立绘');
  for (const a of backgroundsOf(o.sceneAssets)) add(nice, sceneImageUrl(a), '背景');
  return { must: [...must.values()], nice: [...nice.values()] };
}

export interface PrefetchItem {
  url: string;
  /** image = 图(背景、CG),bgm = 曲子 */
  kind: 'image' | 'bgm';
}

/**
 * 当前这条回复里点到的背景和曲子、CG(连同差分)要提前下的,按标签的顺序。
 * 插件开关关掉的那一路不下:音乐关了曲子永远不会响(一首整首下完再解码,十几 MB),CG 关了永远不显示。
 * 背景关了、音乐开着时,背景带的默认曲照下 —— 剧情里照样会换到那首。
 * cgOk:这句的形态里能不能出这张 CG(不能出的不下)
 */
export function prefetchTargets(
  hits: readonly TagHit[],
  sceneAssets: readonly SceneAsset[],
  switches: Pick<PluginSwitches, 'bg' | 'bgm' | 'cg'>,
  cgOk: (cg: SceneAsset) => boolean,
): PrefetchItem[] {
  const out: PrefetchItem[] = [];
  const push = (url: string | null | undefined, kind: PrefetchItem['kind']) => {
    if (url) out.push({ url, kind });
  };
  for (const h of hits) {
    if (h.kind === 'bg') {
      const bg = resolveByLabel(h.label, backgroundsOf(sceneAssets));
      if (switches.bg) push(bg && sceneImageUrl(bg), 'image');
      const def = switches.bgm && bg?.bgm_id ? sceneAssets.find((a) => a.id === bg.bgm_id) : null;
      push(def && sceneImageUrl(def), 'bgm');
    } else if (h.kind === 'bgm') {
      if (!switches.bgm) continue;
      const m = resolveByLabel(h.label, bgmsOf(sceneAssets));
      push(m && sceneImageUrl(m), 'bgm');
    } else if (h.kind === 'cg') {
      if (!switches.cg) continue;
      // CG 和它的差分都先下:翻到那句、换表情时直接切
      const found = resolveByLabel(h.label, cgsOf(sceneAssets));
      const cg = found && cgOk(found) ? found : null;
      for (const a of cg ? [cg, ...cgVariantsOf(sceneAssets, cg.id)] : []) push(sceneImageUrl(a), 'image');
    }
  }
  return out;
}
