/**
 * 新冒出来的回复(发送、插话、继续生成)光标跟过去。从 VNScreen 拆出来的纯逻辑,好测。
 *
 * VNScreen 在渲染时就调它、当场挪光标(和换对话一样),不等 effect:插话会把那条回复截成一个新分支,
 * 光标记着的还是旧分支,对不上就退回这条的第一句。等 effect 再跳的话,中间那一帧画面就是第一句的样子 ——
 * 立绘、CG 先变回去再变回来,第一句那里放的曲子不一样时音乐还会从头放
 * (2026-11-20 用户:开口的时候立绘、CG、音乐要接着上次的,不然有割裂感)
 */

import type { ChatEntry } from '../lib/chatEntry';

/** 视觉小说的播放位置:哪条回复、哪个分支、第几句 */
export interface Cursor {
  id: string;
  swipe: number;
  line: number;
}

/**
 * 最后一条是没见过的回复、光标还不在它上面:跳到它的第一句。别的情况(没有新回复、已经跟过去了)是 null。
 * seen:这段对话里见过的条目;删掉最后一条后露出来的旧回复是见过的,不跳
 */
export function followReply(
  entries: readonly Pick<ChatEntry, 'id' | 'role' | 'swipeIndex'>[],
  seen: ReadonlySet<string>,
  cursor: Cursor | null,
): Cursor | null {
  const last = entries[entries.length - 1];
  if (!last || last.role !== 'assistant' || seen.has(last.id)) return null;
  if (cursor?.id === last.id) return null;
  return { id: last.id, swipe: last.swipeIndex, line: 0 };
}
