/**
 * 舞台上的插图(AI 生图)这一帧看哪条回复的哪句。纯逻辑,有测试。
 *
 * 2026-11-21 用户定:生成的时候保持开口那一刻的样子;新回复一出字,上一张图就收起,
 * 除非新回复自己的第一句有图(图是回复写完以后才画的,画好了挂在第一句就会出来)。
 * - 光标停在一句都还没有的回复上(发出去在等、重新生成刚开始):看上一条有句子的回复的最后一句。
 *   插话时上一条已经截到玩家读到的那句,最后一句就是开口时停的地方;和立绘、背景在这时的样子一样(时间线的 empty)
 * - 有句子了:就看光标这条这句
 */

import type { ChatEntry } from '../lib/chatEntry';
import type { Beat } from '../core/beats';

export function illusSource(
  beats: readonly Pick<Beat, 'entry' | 'parsed'>[],
  index: number,
  line: number,
): { entry: ChatEntry; line: number } | null {
  const b = beats[index];
  if (!b?.parsed) return null;
  if (b.parsed.lines.length > 0) return { entry: b.entry, line };
  for (let i = index - 1; i >= 0; i--) {
    const n = beats[i].parsed?.lines.length ?? 0;
    if (n > 0) return { entry: beats[i].entry, line: n - 1 };
  }
  return null;
}
