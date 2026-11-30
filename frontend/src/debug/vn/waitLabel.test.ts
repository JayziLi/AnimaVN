import { describe, expect, it } from 'vitest';
import { waitLabel } from './waitLabel';

describe('waitLabel', () => {
  it('刚发出去:正在组织语言', () => {
    expect(waitLabel(0, false)).toBe('正在组织语言…');
    expect(waitLabel(14_999, false)).toBe('正在组织语言…');
  });

  it('等久了挂颜文字,越久越着急', () => {
    expect(waitLabel(15_000, false)).toBe('正在组织语言… (・_・;)');
    expect(waitLabel(59_999, false)).toBe('正在组织语言… (・_・;)');
    expect(waitLabel(60_000, false)).toBe('正在组织语言… (；´Д｀)');
    expect(waitLabel(9 * 60_000, false)).toBe('正在组织语言… (；´Д｀)');
  });

  it('思维链来了就是正在思考,等多久都不着急', () => {
    expect(waitLabel(0, true)).toBe('正在思考');
    expect(waitLabel(120_000, true)).toBe('正在思考');
  });
});
