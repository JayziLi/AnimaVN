/**
 * 等回复时对话框上方那行字(还没出正文的时候)。
 *
 * 2026-11-21 用户:很多时候迟迟拿不到回复,光写「正在组织语言」分不清是慢还是卡住了。
 * 一开始「正在组织语言…」,等久了后面换着急的颜文字,看一眼就知道大概等了多久;
 * 思维链来了就是「正在思考」(模型在动,不着急)。秒数照旧另外跟着走。
 */

/** 等了这么久还没字:后面挂颜文字,越久越着急 */
export const WAIT_STAGES: readonly { from: number; face: string }[] = [
  { from: 15_000, face: '(・_・;)' },
  { from: 60_000, face: '(；´Д｀)' },
];

/** elapsed:从发出去算起的毫秒;thinking:思维链已经来了 */
export function waitLabel(elapsed: number, thinking: boolean): string {
  if (thinking) return '正在思考';
  let face = '';
  for (const s of WAIT_STAGES) if (elapsed >= s.from) face = s.face;
  return face ? `正在组织语言… ${face}` : '正在组织语言…';
}
