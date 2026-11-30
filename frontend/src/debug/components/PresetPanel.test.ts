import { describe, expect, it } from 'vitest';
import { touchDropAt } from './PresetPanel';

/** 一列行高 30、首尾相接的行;true = 自动补的灰行 */
const rowsOf = (autos: boolean[]) => autos.map((auto, d) => ({ top: d * 30, height: 30, auto }));

/** 导入的酒馆预设:编排 0–5,中间穿插 4 行自动补的插件块,后面编排 6–10 */
const rows = rowsOf([
  false, false, false, false, false, false, // main … 对话历史
  true, true, true, true, // 立绘 / 背景 / 外语 / 别替玩家说话(自动补)
  false, false, false, false, false, // rule1 … rule4、jailbreak
]);
/** 第 d 行(屏幕上从上往下数,灰行也数)的上半截 / 下半截 */
const upper = (d: number) => d * 30 + 5;
const lower = (d: number) => d * 30 + 25;

describe('touchDropAt 手机拖动排序的落点', () => {
  it('灰行之前:手指在哪行,就落在哪行', () => {
    expect(touchDropAt(rows, upper(0))).toEqual({ index: 0, before: true });
    expect(touchDropAt(rows, lower(2))).toEqual({ index: 3, before: true });
  });

  it('过了灰行:手指在 rule1 的上半截,落在 rule1 前面(编排第 6 块),不往下错 4 行', () => {
    expect(touchDropAt(rows, upper(10))).toEqual({ index: 6, before: true });
    expect(touchDropAt(rows, upper(12))).toEqual({ index: 8, before: true });
  });

  it('手指停在灰行上:落到下面第一块编排行的前面', () => {
    expect(touchDropAt(rows, upper(7))).toEqual({ index: 6, before: true });
    expect(touchDropAt(rows, lower(9))).toEqual({ index: 6, before: true });
  });

  it('最后几块也拖得到:手指在最后一行下半截或更下面,落在最后一块后面', () => {
    expect(touchDropAt(rows, upper(14))).toEqual({ index: 10, before: true });
    expect(touchDropAt(rows, lower(14))).toEqual({ index: 10, before: false });
    expect(touchDropAt(rows, 9999)).toEqual({ index: 10, before: false });
  });

  it('灰行排在最后:手指在它们上面,落在最后一块编排行后面', () => {
    const tail = rowsOf([false, false, true, true]);
    expect(touchDropAt(tail, upper(3))).toEqual({ index: 1, before: false });
  });

  it('没有编排行(只有灰行或什么都没有)就没有落点', () => {
    expect(touchDropAt(rowsOf([true, true]), 10)).toBeNull();
    expect(touchDropAt([], 10)).toBeNull();
  });
});
