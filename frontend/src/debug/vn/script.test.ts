import { describe, expect, it } from 'vitest';
import { parseReply } from './script';
import { vnTagKinds } from './tags';

const kinds = vnTagKinds('<sprite:{表情}>', '<bg:{场景}>', '<bgm:{音乐}>', '<cg:{CG}>');
const opts = { charName: '星绘', userName: 'Lj', tags: kinds, streaming: false };
const speakers = (raw: string) => parseReply(raw, opts).lines.map((l) => [l.speaker, l.text]);

describe('name prefixes', () => {
  it('reads a bold name before a quote as the speaker', () => {
    expect(speakers('**星绘**：「欢迎回来。」\n**店员**：「两位里面请。」\n**店员：**「这边。」')).toEqual([
      ['星绘', '「欢迎回来。」'],
      ['店员', '「两位里面请。」'],
      ['店员', '「这边。」'],
    ]);
  });

  it('still treats 她说： as narration leading into the line', () => {
    expect(speakers('她说：「好。」')).toEqual([
      [null, '她说：'],
      ['星绘', '「好。」'],
    ]);
  });
});

describe('script-style lines without quotes', () => {
  it("reads 名字：台词 as dialogue for the character's and the player's names", () => {
    expect(speakers('星绘：欢迎回来，今天累不累？\nLj：还好，就是有点饿。\n**星绘**：那我去热一下晚饭。')).toEqual([
      ['星绘', '欢迎回来，今天累不累？'],
      ['Lj', '还好，就是有点饿。'],
      ['星绘', '那我去热一下晚饭。'],
    ]);
  });

  it('leaves other 名词：内容 lines as narration', () => {
    expect(speakers('时间：晚上八点。\n地点：客厅')).toEqual([
      [null, '时间：晚上八点。'],
      [null, '地点：客厅'],
    ]);
  });

  it('puts a tag written before a script line on that line', () => {
    const p = parseReply('<sprite:微笑>星绘：欢迎回来。', opts);
    expect(p.lines.map((l) => l.speaker)).toEqual(['星绘']);
    expect(p.hits.map((h) => [h.label, h.lineIndex])).toEqual([['微笑', 0]]);
  });
});

// 句检查器靠它写「台词前没写名字,默认是她」
describe('named: the speaker came from a 名字： prefix', () => {
  const named = (raw: string) => parseReply(raw, opts).lines.map((l) => [l.speaker, l.named]);

  it('set on quotes after a name (bold too) and on script lines; not on default quotes or narration', () => {
    expect(named('**星绘**：「欢迎回来。」\n店员：「两位里面请。」\n「快进来。」\n她说：「好。」\n星绘：去热饭。')).toEqual([
      ['星绘', true],
      ['店员', true],
      ['星绘', undefined],
      [null, undefined],
      ['星绘', undefined],
      ['星绘', true],
    ]);
  });

  it('every chunk of a long named line carries it', () => {
    const long = `「${'今天也辛苦了。'.repeat(20)}」`;
    const withName = named(`星绘：${long}`);
    expect(withName.length).toBeGreaterThan(1);
    expect(withName.every(([, n]) => n === true)).toBe(true);
    const script = named(`星绘：${'今天也辛苦了。'.repeat(20)}`);
    expect(script.length).toBeGreaterThan(1);
    expect(script.every(([, n]) => n === true)).toBe(true);
    expect(named(long).every(([, n]) => n === undefined)).toBe(true);
  });

  it('leaves the key out when not named (lines look exactly as before)', () => {
    const [line] = parseReply('「你好。」', opts).lines;
    expect('named' in line).toBe(false);
  });
});

// 2026-10-06:真实回复里还没碰到过,但会出空台词 / 只有标点的一句
describe('no empty or punctuation-only lines', () => {
  it('a bold name alone on its line gives no empty line', () => {
    const lines = speakers('**星绘：**\n「早上好。」');
    expect(lines.every(([, text]) => String(text).trim() !== '')).toBe(true);
  });

  it('a hard cut right before the last 。 does not leave 。 on its own', () => {
    const long = '她' + '走'.repeat(89) + '。';
    const lines = speakers(long);
    expect(lines.every(([, text]) => !/^[。」]+$/.test(String(text)))).toBe(true);
    expect(lines.map(([, t]) => t).join('')).toBe(long);
  });

  it('a stray closing quote from nested quotes is not a line of its own', () => {
    const lines = speakers('「他说「明天见」就走了。」');
    expect(lines.every(([, text]) => String(text).trim() !== '」')).toBe(true);
  });
});

// 2026-11-18 流式压测:标签的大写写法漏进正文;裸的 <sprite> 让流式时后面整句藏到换行
describe('标签的大小写', () => {
  it('<Sprite:…>、<BG:…> 照样摘掉、照样生效', () => {
    const r = parseReply('<BG:教室><Sprite:微笑>「早上好。」', opts);
    expect(r.lines.map((l) => [l.speaker, l.text])).toEqual([['星绘', '「早上好。」']]);
    expect(r.hits.map((h) => [h.kind, h.label, h.lineIndex])).toEqual([
      ['sprite', '微笑', 0],
      ['bg', '教室', 0],
    ]);
  });
});

describe('流式时只藏写了一半的标签', () => {
  const streaming = { ...opts, streaming: true };
  const shown = (raw: string) => parseReply(raw, streaming).lines.map((l) => l.text);

  it('像是没写完的标签照样藏起来(大写的也藏)', () => {
    for (const tail of ['<', '<spr', '<sprite', '<sprite ', '<sprite:', '<sprite：', '<sprite:开', '<sprite: 开心', '<sprite>', '<sprite>开心', '<Spri', '<SPRITE:开', '<bg:教', '<我']) {
      expect(shown(`她笑了。${tail}`), tail).toEqual(['她笑了。']);
    }
  });

  it('裸的 <sprite> 后面接的是台词:不藏,和写完以后的样子一样', () => {
    for (const raw of ['<sprite>「早上', '<sprite>「早上好。」她说', '她笑了。<sprite>“早上', '<sprite>她笑了笑，', '<sprite:>「早上']) {
      expect(parseReply(raw, streaming).lines, raw).toEqual(parseReply(raw, opts).lines);
    }
  });

  it('前缀后面写了超过一个名字长度的字,就不是标签了', () => {
    const raw = `她笑了。<sprite:${'开'.repeat(41)}`;
    expect(shown(raw).join('')).toBe(parseReply(raw, opts).lines.map((l) => l.text).join(''));
    expect(shown(`她笑了。<sprite:${'开'.repeat(40)}`)).toEqual(['她笑了。']);
    // <sprite:> 的那个 > 被标签正则算进名字里,所以名字只剩 39 个字的位置
    const closed = `她笑了。<sprite:>${'开'.repeat(40)}`;
    expect(shown(closed).join('')).toBe(parseReply(closed, opts).lines.map((l) => l.text).join(''));
    expect(shown(`她笑了。<sprite:>${'开'.repeat(39)}`)).toEqual(['她笑了。']);
  });

  it('正经冒号后面的名字里带引号、逗号的(真实回复里有),写完之前照样藏', () => {
    for (const tail of ['<sprite:「微', '<sprite:「微笑」', '<sprite:微笑，脸', '<sprite：smile，blu']) {
      expect(shown(`「早。」${tail}`), tail).toEqual(['「早。」']);
    }
  });

  it('写成 <sprite>微笑</sprite> 的:收尾那半截没写完时也藏着', () => {
    expect(parseReply('「早。」<sprite>微笑</sprite>', opts).lines.map((l) => l.text)).toEqual(['「早。」']);
    for (const tail of ['<sprite>微笑<', '<sprite>微笑</', '<sprite>微笑</spri', '<sprite>微笑</sprite']) {
      expect(shown(`「早。」${tail}`), tail).toEqual(['「早。」']);
    }
  });

  it('写成 <sprite:>微笑> 的(冒号后面多了个 >):整段把它当一个标签摘掉,写完之前也一直藏着', () => {
    expect(parseReply('她笑了。<sprite:>微笑>', opts).lines.map((l) => l.text)).toEqual(['她笑了。']);
    for (const tail of ['<sprite:>', '<sprite:>微', '<sprite:>微笑', '<sprite :>微笑', '<sprite:> 微笑', '<Sprite：>微笑']) {
      expect(shown(`她笑了。${tail}`), tail).toEqual(['她笑了。']);
    }
  });

  it('一个字一个字写出来,露出来的字只往后长,不会先露出来再消失', () => {
    for (const raw of ['她笑了。<sprite:>微笑>「早上好。」', '她笑了。<sprite>微笑>「早上好。」', '她笑了。<Sprite:微笑>「早上好。」']) {
      const final = parseReply(raw, opts).lines.map((l) => l.text).join('\n');
      for (let k = 1; k <= raw.length; k++) {
        const now = shown(raw.slice(0, k)).join('\n');
        expect(final.startsWith(now), `${raw} 写到第 ${k} 个字:${now}`).toBe(true);
      }
    }
  });

  it('写到别的地方去了(<spriteX、<spa)不算这个标签', () => {
    expect(shown('她笑了。<spriteX')).toEqual(parseReply('她笑了。<spriteX', opts).lines.map((l) => l.text));
    expect(shown('她笑了。<spa')).toEqual(parseReply('她笑了。<spa', opts).lines.map((l) => l.text));
  });
});
