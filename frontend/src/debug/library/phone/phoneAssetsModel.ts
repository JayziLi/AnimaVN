/**
 * 手机局内菜单「素材」页(PhoneAssets)的纯逻辑:每一行的小字、包列表怎么排、「给她用」怎么写绑定、换完提示什么。
 * 11-07 用户在效果图里挑了 A:素材 → 立绘 / 背景 / BGM / CG → 包列表 → 看一眼再换。
 * 换法和电脑版素材页页头「给「她」用」一样(AssetLibrary.giveToActive):立绘整个换,CG 换掉导入的(AI 生成的留着),
 * 背景、BGM 只换自己那一栏。
 */

import type { CardSceneParts } from '../../lib/api';
import { giveCgPack } from '../../studio/editors/cgEdit';
import type { CardBindingWriter } from '../libraryApi';
import { KIND_INFO, sortItems, type LibraryItem } from '../libraryModel';

/** 手机上能换的四样(声音在游戏里的语音浮窗换) */
export type PhoneKind = 'sprite' | 'bg' | 'bgm' | 'cg';

export const PHONE_KINDS: readonly PhoneKind[] = ['sprite', 'bg', 'bgm', 'cg'];

/** 列表页细栏上的斜体英文 */
export const PHONE_KIND_EN: Record<PhoneKind, string> = {
  sprite: 'Sprite',
  bg: 'Background',
  bgm: 'Music',
  cg: 'Event',
};

/** 这张卡现在绑着的(背景页只算背景那一边,BGM 页同理,后端已经分好) */
export function inUse(items: readonly LibraryItem[], cardId: string): LibraryItem[] {
  return items.filter((i) => i.card_ids.includes(cardId));
}

/** 一行底下的小字:用的那个包 · 张数;两个以上只列名字;一个都没有是「不用」 */
export function usingLine(kind: PhoneKind, items: readonly LibraryItem[], cardId: string): string {
  const using = inUse(items, cardId);
  if (using.length === 0) return '不用';
  if (using.length > 1) return using.map((i) => i.name).join('、');
  return `${using[0].name} · ${using[0].count} ${KIND_INFO[kind].unit}`;
}

/** 包列表:在用的在前,其他按名字 */
export function packGroups(items: readonly LibraryItem[], cardId: string): { using: LibraryItem[]; others: LibraryItem[] } {
  const using = inUse(items, cardId);
  const others = sortItems(
    items.filter((i) => !i.card_ids.includes(cardId)),
    'name',
  );
  return { using, others };
}

/**
 * 给她用:立绘整个换成这一个;背景、BGM 只换自己那一栏,另一栏照现在的原样写回去。
 * CG 照卡编辑器 CG 栏的规矩(giveCgPack):换的是导入的包,生图收藏的 AI 包留着 —— 要先读她现在绑着哪些(readCg),
 * cgPacks 是 CG 包列表(看哪个是 AI 生成的)。CG 传 null = 不用 CG
 */
export async function giveTo(
  writer: CardBindingWriter,
  kind: PhoneKind,
  cardId: string,
  packId: string | null,
  readScene: () => Promise<CardSceneParts>,
  readCg: () => Promise<readonly string[]>,
  cgPacks: readonly { id: string; generated?: boolean | null }[],
): Promise<void> {
  const ids = packId ? [packId] : [];
  if (kind === 'sprite') return writer.sprite(cardId, ids);
  if (kind === 'cg') return writer.cg(cardId, packId ? giveCgPack(await readCg(), cgPacks, packId) : []);
  const now = await readScene();
  return writer.scene(cardId, kind === 'bg' ? { bg: ids, bgm: now.bgm } : { bg: now.bg, bgm: ids });
}

/** 换完的提示(和电脑版素材页同一句);packName 是 null = 关了 CG */
export function usedMessage(cardName: string, packName: string | null): string {
  return packName === null ? `「${cardName}」不用 CG 了` : `「${cardName}」现在用「${packName}」了`;
}
