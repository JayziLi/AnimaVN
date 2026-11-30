import { describe, expect, it, vi } from 'vitest';
import { menuEscStep } from './menuEsc';

describe('menuEscStep:菜单开着时按 Esc,一层一层退', () => {
  it('焦点在打字框里:先只是退出打字框,不问页里、不关菜单', () => {
    const inner = vi.fn(() => true);
    expect(menuEscStep(true, 'log', inner)).toBe('blur');
    expect(inner).not.toHaveBeenCalled();
  });

  it('历史页开着大图 / 在改原文(焦点不在打字框里):先关大图、退出编辑,菜单不关', () => {
    const inner = vi.fn(() => true);
    expect(menuEscStep(false, 'log', inner)).toBe('inner');
    expect(inner).toHaveBeenCalledTimes(1);
  });

  it('历史页里没有要先退的:关菜单', () => {
    expect(menuEscStep(false, 'log', () => false)).toBe('close');
  });

  it('别的页:直接关菜单,不问历史页', () => {
    const inner = vi.fn(() => true);
    expect(menuEscStep(false, 'save', inner)).toBe('close');
    expect(inner).not.toHaveBeenCalled();
  });
});
