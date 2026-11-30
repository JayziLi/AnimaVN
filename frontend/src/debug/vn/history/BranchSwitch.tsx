/**
 * 历史标题里的分支名(10-31):点一下往下展开这张卡的全部对话,排成分支树(和调试台「对话历史」同一个排法),点一条就换过去。
 * 游戏上的历史小窗口(PopWindow 的 where)和菜单历史页的页头都放这一个。
 * 开着时 Esc / 点外面先收起列表;小窗口在捕获阶段就接住 Esc,所以开着时把「收起」挂在 escRef 上让它先问
 */

import { useEffect, useRef, useState, type KeyboardEvent, type MutableRefObject } from 'react';
import type { ChatSummary } from '../../lib/api';
import { parseUtc, relTime } from '../../lib/time';
import { chatLabel } from '../menuLabel';
import { GameIcon } from '../ui/GameIcon';
import { branchRows } from './logic';
import './history.css';

export function BranchSwitch({
  chats,
  currentId,
  label,
  charName,
  disabled = false,
  onPick,
  escRef,
}: {
  chats: ChatSummary[];
  currentId: string | null;
  /** 按钮上写的:现在这条对话的名字 */
  label: string;
  charName: string;
  /** 在生成 / 在读档:先不给换 */
  disabled?: boolean;
  onPick: (id: string) => void;
  escRef?: MutableRefObject<(() => boolean) | null>;
}) {
  const [open, setOpen] = useState(false);
  const shown = open && !disabled;
  const root = useRef<HTMLSpanElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!shown) return;
    const away = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', away, true);
    if (escRef)
      escRef.current = () => {
        setOpen(false);
        btn.current?.focus({ preventScroll: true });
        return true;
      };
    // 光标放在现在这条上(列表长时滚到它)
    const on = list.current?.querySelector<HTMLElement>('.vh-bs-row.on') ?? list.current?.querySelector<HTMLElement>('.vh-bs-row');
    on?.focus({ preventScroll: true });
    on?.scrollIntoView({ block: 'nearest' });
    return () => {
      document.removeEventListener('pointerdown', away, true);
      if (escRef) escRef.current = null;
    };
  }, [shown, escRef]);

  // 菜单里没有捕获阶段的 Esc:在这里接住(preventDefault 了,游戏那边就不再关菜单);上下键在几条之间挪
  const onKey = (e: KeyboardEvent) => {
    if (!shown) return;
    if (e.key === 'Escape' && !e.nativeEvent.isComposing) {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      btn.current?.focus({ preventScroll: true });
      return;
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const rows = [...(list.current?.querySelectorAll<HTMLElement>('.vh-bs-row') ?? [])];
    if (rows.length === 0) return;
    e.preventDefault();
    const at = rows.indexOf(document.activeElement as HTMLElement);
    const next = e.key === 'ArrowDown' ? Math.min(rows.length - 1, at + 1) : Math.max(0, at - 1);
    rows[next].focus();
  };

  const rows = shown ? branchRows(chats, parseUtc) : [];
  return (
    <span className={`vh-bs${shown ? ' open' : ''}`} ref={root} onKeyDown={onKey}>
      <button
        ref={btn}
        type="button"
        className="vh-bs-btn"
        aria-haspopup="listbox"
        aria-expanded={shown}
        disabled={disabled}
        title="换分支"
        onClick={() => setOpen((o) => !o)}
      >
        <span className="t">{label}</span>
        <GameIcon name="down" size={14} />
      </button>
      {shown && (
        <div className="vh-bs-pop" role="listbox" aria-label="分支" ref={list}>
          {rows.map(({ chat: c, depth }) => {
            const on = c.id === currentId;
            return (
              <button
                key={c.id}
                type="button"
                role="option"
                aria-selected={on}
                className={`vh-bs-row${on ? ' on' : ''}`}
                // 一条接一条往下分的会越缩越深:缩到第 4 层就不再往里缩,名字别被挤没
                style={{ paddingLeft: 12 + Math.min(depth, 4) * 16 }}
                onClick={() => {
                  setOpen(false);
                  if (!on) onPick(c.id);
                }}
              >
                {depth > 0 && <GameIcon name="branch" size={13} className="vh-bs-ic" />}
                <span className="vh-bs-name">{chatLabel(c.name, charName) || '未命名'}</span>
                <span className="vh-bs-meta">
                  {on && <em>现在</em>}
                  {c.message_count} 条 · {relTime(c.updated_at)}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </span>
  );
}
