/**
 * 翻回历史往下看:一条回复读完,后面是当时玩家发的话(一句句弹成选项),再后面是下一条回复。
 * 从 VNScreen 拆出来的纯逻辑,好测。
 */

import type { Beat } from '../core/beats';
import { playerSaid } from './echo';

export interface Between {
  /** 这条回复和下一条回复之间玩家说的话 */
  said: string[];
  /** 下一条回复;这条已经是最新的就是 null(后面的玩家话也不弹) */
  next: Beat | null;
}

/**
 * 第 beatIndex 条回复读完以后:中间玩家说了什么、下一条是哪条回复。
 * 切不出句子的回复(只写了个立绘标签就被停下、整条只有「……」)当没有:翻到它上面对话框是空的、
 * 点不动,往下读会卡在这条。立绘、背景按时间线逐条累计,它里面的标签照样算进下一条开头的样子。
 * 最后一条不跳(跳了就停在前一条上,一开口反倒分出新故事线);正在写、还没出第一句的也不跳(要跟到新回复上)
 */
export function replyAfter(beats: readonly Beat[], beatIndex: number, lastAssistantIndex: number): Between {
  const said: string[] = [];
  for (let i = beatIndex + 1; beatIndex >= 0 && i < beats.length; i++) {
    const b = beats[i];
    if (b.parsed) {
      const empty = b.parsed.lines.length === 0 && !b.entry.streaming && i !== lastAssistantIndex;
      if (!empty) return { said, next: b };
      continue;
    }
    const t = playerSaid(b.raw);
    if (t) said.push(t);
  }
  return { said: [], next: null };
}
