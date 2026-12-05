import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * 界面上统一叫「Decision 模型」(设计 2026-12-04-decision-models-design.md 4.4):
 * 源码里的字符串和 JSX 文字不该再泛指 Jev。代码名(JevPage、jev.ts、'jev')不算 —— 只查引号里和标签之间的字。
 */

const ROOT = join(__dirname);
const ALLOWED = [/Jev 官方/, /Jev\(环境变量\)/, /JEV_API_KEY/, /jev-latest/, /typesafe\/jev/, /Jev、OpenRouter/];

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === 'node_modules' ? [] : files(p);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [p] : [];
  });
}

function offenders(source: string): string[] {
  const code = source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .split('\n')
    .filter((line) => !/^\s*\/\//.test(line) && !/^\s*(import|export)\b.*from\s/.test(line))
    // 行尾注释(「// 」前面有空格;网址里的 // 前面没有)
    .map((line) => line.replace(/\s\/\/\s[^\r\n]*/, ''))
    .join('\n');
  const found: string[] = [];
  const literal = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
  // 标签、{表达式} 之间的字(可能自己占一行);只收含中文的(跨行时两头之间常是类型、比较式这些代码)
  const jsxText = /[>}]([^<>{}]*)[<{]/g;
  for (const m of code.matchAll(literal)) found.push(m[0]);
  for (const m of code.matchAll(jsxText)) {
    for (const line of m[1].split('\n')) if (/[一-鿿]/.test(line)) found.push(line.trim());
  }
  return found.filter((s) => /Jev/.test(s) && !/^['"`]\.{1,2}\//.test(s) && !ALLOWED.some((a) => a.test(s)));
}

describe('界面文字里不再泛指 Jev', () => {
  it('源码里没有剩下的', () => {
    const bad = files(ROOT).flatMap((f) => offenders(readFileSync(f, 'utf8')).map((s) => `${relative(ROOT, f)}: ${s}`));
    expect(bad).toEqual([]);
  });
});
