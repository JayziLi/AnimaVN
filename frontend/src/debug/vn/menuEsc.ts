/**
 * 菜单开着时按 Esc 先做哪一步(从 VNScreen 的键盘 effect 拆出来,好测):一层一层退。
 */

import type { MenuPage } from './VNMenu';

export type MenuEscStep = 'blur' | 'inner' | 'close';

/**
 * - 焦点在打字框里:先只是退出打字框(blur),再按一次才往外退
 * - 历史页:先问页里(开着大图先关大图、在改原文就先退出编辑),它接了(inner 返回 true)菜单不关
 * - 其余:关菜单(菜单盖在封面上时,关了就回封面)
 */
export function menuEscStep(isText: boolean, page: MenuPage, inner: () => boolean): MenuEscStep {
  if (isText) return 'blur';
  // 和游戏上的历史小窗口一样(它在 PopWindow 的 onEsc 里先问页里):不然开着大图、或者改原文时点了一下
  // 列表空白处,一按 Esc 整个菜单连大图 / 没保存的改动一起关掉
  if (page === 'log' && inner()) return 'inner';
  return 'close';
}
