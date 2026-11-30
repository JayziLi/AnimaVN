import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * DebugApp 四千多行、一堆后端调用,node 里画不出来(没有 jsdom)。这几处毛病出在「谁把哪份数据传给谁」
 * 这种接线上,这里直接读源码把接线锁住:改名、挪位置导致这些用例挂了,对照注释里说的意思改用例就行
 */
const src = readFileSync(fileURLToPath(new URL('./DebugApp.tsx', import.meta.url)), 'utf8');

/** 组件里 `const name = ...` 这一段:到下一个同级的 const 或注释为止 */
const body = (name: string): string => {
  const start = src.indexOf(`\n  const ${name} = `);
  expect(start, `找不到 ${name}`).toBeGreaterThan(-1);
  const ends = ['\n  const ', '\n  /**', '\n  // ']
    .map((m) => src.indexOf(m, start + 1))
    .filter((i) => i > -1);
  return src.slice(start, Math.min(...ends));
};

describe('插话 / 翻回历史开口:Jev 拿到的是这次真正的前文', () => {
  it('startJev 先用调用方给的前文,不给才读 latest(latest 要等提交后才换)', () => {
    expect(body('startJev')).toMatch(/\w+\s*\?\?\s*latest\.current\.entries\.filter/);
  });

  it('runGeneration 把前文原样交给 startJev', () => {
    expect(body('runGeneration')).toMatch(/startJev\([\s\S]*?\.before,?\s*\)/);
  });

  it('sendAfter 交的是截断过的 base 加上玩家这句,和放进列表的是同一条', () => {
    const s = body('sendAfter');
    expect(s).toMatch(/setEntries\(\[\.\.\.base, userEntry, pending\]\)/);
    expect(s).toMatch(/runGeneration\([\s\S]*before:\s*\[\.\.\.base, userEntry\]/);
  });
});

describe('翻回历史开口:这一轮宏改的变量写进新分出来的对话', () => {
  it('branchFromHistory 把新对话的 id 交给 sendAfter', () => {
    expect(body('branchFromHistory')).toMatch(/sendAfter\([^;]*created\.id\s*\)/);
  });

  it('sendAfter 原样转给 runGeneration,runGeneration 按它写变量', () => {
    expect(body('sendAfter')).toMatch(/runGeneration\([\s\S]*\bchat\b/);
    expect(body('runGeneration')).toMatch(/commitVariables\(snapshot\.variables,\s*\w+\.chat\)/);
  });
});

describe('快速连点两张卡', () => {
  it('等人设的时候又点了别的卡:先作废,不再换上一张卡绑的预设', () => {
    const s = body('selectCard');
    const persona = s.indexOf('await applyBoundPersona(row.id)');
    const check = s.indexOf('seq !== cardSeq.current');
    const preset = s.indexOf('applyBoundPreset(row.id)');
    expect(persona).toBeGreaterThan(-1);
    expect(check).toBeGreaterThan(persona);
    expect(preset).toBeGreaterThan(check);
  });
});

describe('切对话还在读的时候不开生成', () => {
  it('latest 里带着 chatLoading', () => {
    expect(src).toMatch(/useRef\(\{ entries, tainted, sending, chatLoading \}\)/);
    expect(src).toMatch(/latest\.current = \{ entries, tainted, sending, chatLoading \}/);
  });

  it('重新生成、右滑、报错卡上的换模型都先看它', () => {
    for (const name of ['regenerateLast', 'swipe', 'retryWithModel']) {
      expect(body(name), name).toMatch(/chatLoading\)\s*return/);
    }
  });
});

describe('正在写的那条回复不让改、不让删', () => {
  it('editMessage / deleteAt 碰到流式中的条目直接不动', () => {
    for (const name of ['editMessage', 'deleteAt']) {
      expect(body(name), name).toMatch(/\.streaming\)\s*return/);
    }
  });
});
