import { describe, expect, it } from 'vitest';
import { buildTagRegExp } from './common';

const labels = (re: RegExp | null, text: string) => [...text.matchAll(re!)].map((m) => m[1]);

describe('标签正则', () => {
  const re = buildTagRegExp('<sprite:{表情}>', '{表情}');

  it('原来就认的写法照旧:全角冒号、多空格、冒号写成 >', () => {
    expect(labels(re, '<sprite:微笑>a<sprite：开心>b<sprite: 害羞>c<sprite>生气>')).toEqual([
      '微笑',
      '开心',
      '害羞',
      '生气',
    ]);
  });

  it('不分大小写:<Sprite:…>、<SPRITE：…> 也是立绘标签', () => {
    expect(labels(re, '<Sprite:微笑>「早。」<SPRITE：开心>「嗯。」<sPrItE>害羞>')).toEqual(['微笑', '开心', '害羞']);
  });

  it('只拿正则的 source 重新拼(带 g 不带 i)也不分大小写 —— 控制台和历史页就是这么用的', () => {
    const rebuilt = new RegExp(re!.source, 'g');
    expect(labels(rebuilt, '<Sprite:微笑><BG:教室>')).toEqual(['微笑']);
    const bg = buildTagRegExp('<bg:{场景}>', '{场景}');
    expect(labels(new RegExp(bg!.source, 'g'), '<BG:教室><Bg：走廊>')).toEqual(['教室', '走廊']);
  });

  it('模板里不是英文字母的部分照原样比', () => {
    const cn = buildTagRegExp('【表情:{表情}】', '{表情}');
    expect(labels(cn, '【表情：微笑】「早。」【表情:开心】')).toEqual(['微笑', '开心']);
    expect(labels(buildTagRegExp('<sprite.{表情}>', '{表情}'), '<spriteX微笑><Sprite.开心>')).toEqual(['开心']);
  });
});
