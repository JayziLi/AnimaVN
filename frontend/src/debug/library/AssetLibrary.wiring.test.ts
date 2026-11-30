import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * 素材管理页中间显示哪个包:算法在 libraryModel 的 pickSelected(pickSelected.test.ts 测过),
 * 这里锁的是 AssetLibrary 里「什么时候记住、什么时候忘掉上次显示的」这几处接线。
 * AssetLibrary 一堆后端调用,node 里画不出来(没有 jsdom),照 DebugApp.wiring.test.ts 的办法直接读源码。
 * 改名、挪位置导致这些用例挂了,对照注释里说的意思改用例就行。
 *
 * 规矩:没在左栏点过时,后台重读让列表重排(删差分变小、改名、绑卡被筛掉)中间接着显示原来那个;
 * 玩家自己改搜索、筛选、排序,中间换成新列表排第一的(和以前一样);删掉了也回到排第一的。
 */
const src = readFileSync(fileURLToPath(new URL('./AssetLibrary.tsx', import.meta.url)), 'utf8');

/** 组件里 `const name = ...` 这一段:到下一个同级的 const 或注释为止 */
const body = (name: string): string => {
  const start = src.indexOf(`\n  const ${name} = `);
  expect(start, `找不到 ${name}`).toBeGreaterThan(-1);
  const ends = ['\n  const ', '\n  /**', '\n  // ']
    .map((m) => src.indexOf(m, start + 1))
    .filter((i) => i > -1);
  return src.slice(start, Math.min(...ends));
};

/** JSX 里 `name={...}` 这一个属性:到下一行缩进不比它深的(下一个属性、`}}`、标签结尾)为止 */
const prop = (name: string, from = 0): string => {
  const m = new RegExp(`\\n( +)${name}=\\{`).exec(src.slice(from));
  expect(m, `找不到 ${name}=`).not.toBeNull();
  const start = from + m!.index + 1;
  const rest = src.slice(start);
  const end = rest.search(new RegExp(`\\n {0,${m![1].length}}(?=\\S)`));
  expect(end, `${name}= 后面找不到结尾`).toBeGreaterThan(-1);
  return src.slice(start, start + end);
};

const forgetsThisTab = /shown\.current\[kind\]\s*=\s*undefined|shown\.current\s*=\s*\{\s*\}/;

describe('素材管理页:中间显示哪个包的接线', () => {
  it('中间显示的交给 pickSelected,带上这个页签上次显示的那个', () => {
    expect(src).toMatch(/const selected = kind \? pickSelected\(route\.id,\s*shown\.current\[kind\],\s*all,\s*visible\)/);
  });

  it('每次显示的那个都记下来(下次列表重排还认它)', () => {
    expect(src).toMatch(/useEffect\(\(\) => \{\s*if \(kind && selectedId\) shown\.current\[kind\] = selectedId;/);
  });

  it('删掉一个包:先忘掉它,再回到排第一的', () => {
    const s = body('remove');
    const forget = s.indexOf('shown.current[k] = undefined');
    const route = s.indexOf('onRoute({ tab: k, id: null })');
    expect(forget).toBeGreaterThan(-1);
    expect(route).toBeGreaterThan(forget);
  });

  it('自己换排序:忘掉上次显示的,中间换成新顺序排第一的', () => {
    const s = prop('onSort');
    expect(s).toMatch(forgetsThisTab);
    expect(s).toContain('setSorts');
  });

  it('自己点筛选(未绑定 / 重复 / 在用…):忘掉上次显示的,中间换成筛完排第一的', () => {
    const s = prop('onFilter');
    expect(s).toMatch(forgetsThisTab);
    expect(s).toContain('setFilters');
  });

  it('在搜索框打字:五个页签共用这一个搜索,上次显示的全部忘掉', () => {
    const search = src.indexOf('className="lib-search"');
    expect(search).toBeGreaterThan(-1);
    const s = prop('onChange', search);
    expect(s).toMatch(/shown\.current\s*=\s*\{\s*\}/);
    expect(s).toContain('setQuery(e.target.value)');
  });
});
