import { describe, expect, it } from 'vitest';
import type { VNLine } from '../vn/script';
import { vnTagKinds } from '../vn/tags';
import { parseBilingual } from './lang';

const kinds = vnTagKinds('<sprite:{表情}>', '<bg:{场景}>', '<bgm:{音乐}>', '<cg:{CG}>');
const parse = (raw: string, streaming: boolean) =>
  parseBilingual(raw, { charName: '星绘', userName: '我', tags: kinds, streaming });
/** 一句显示成什么样:中文、挂着的日语、是不是只有日语 */
const look = (l: VNLine) => [l.text, l.ja ?? null, Boolean(l.jaOnly)];
const shown = (raw: string, streaming = true) => parse(raw, streaming).lines.map(look);

/** 一个字一个字喂进去(模拟流式),每一步都切一次;返回第一处不对的地方,都对是 null */
function firstUnstable(full: string): string | null {
  const final = parse(full, false).lines.map(look);
  for (let p = 1; p <= full.length; p++) {
    const lines = parse(full.slice(0, p), true).lines.map(look);
    const n = lines.length;
    // 写完的句子(最后一句之前的)以后不该再变
    for (let i = 0; i < n - 1; i++) {
      if (JSON.stringify(lines[i]) !== JSON.stringify(final[i])) return `第 ${p} 字:第 ${i} 句 ${JSON.stringify(lines[i])}`;
    }
    // 正在写的那句只能往后长
    const [text, ja] = lines[n - 1] ?? ['', null];
    const [fText, fJa] = final[n - 1] ?? ['', null];
    if (!String(fText).startsWith(String(text)) || (ja && !String(fJa ?? '').startsWith(String(ja)))) {
      return `第 ${p} 字:正在写的第 ${n - 1} 句 ${JSON.stringify(lines[n - 1])}`;
    }
  }
  return null;
}

const PAIRS = `「おはよう。」
「早上好。」
「今日は寒いね。」
「今天好冷啊。」
東京駅前で、彼女は足を止めた。
在东京站前，她停下了脚步。
「ぁ……待って！」
「ぁ……等一下！」
「……」
「……」
彼女は小さく笑った。
她轻轻地笑了。`;

/** 日语行里混进一句中文、先中后日写反了的一对 */
const MIXED = `「おはよう。」
「早上好。」
「今夜は、よく歩いたね。你的腿，一定也很累了吧。」
「今晚走了好多路呢。你的腿，一定也很累了吧。」
她点了点头。
彼女は頷いた。
「ありがとう。」
「谢谢。」`;

describe('parseBilingual:整段解析', () => {
  it('日语挂到它下面那行中文上;「……」写两遍的,前一遍当日语', () => {
    expect(shown(PAIRS, false)).toEqual([
      ['「早上好。」', '「おはよう。」', false],
      ['「今天好冷啊。」', '「今日は寒いね。」', false],
      ['在东京站前，她停下了脚步。', '東京駅前で、彼女は足を止めた。', false],
      ['「ぁ……等一下！」', '「ぁ……待って！」', false],
      ['「……」', '「……」', false],
      ['她轻轻地笑了。', '彼女は小さく笑った。', false],
    ]);
  });

  it('写反了的挂到上面那行;混进日语行的中文句子去掉;没有中文的日语留在正文里', () => {
    expect(shown(MIXED, false)).toEqual([
      ['「早上好。」', '「おはよう。」', false],
      ['「今晚走了好多路呢。你的腿，一定也很累了吧。」', '「今夜は、よく歩いたね。」', false],
      ['她点了点头。', '彼女は頷いた。', false],
      ['「谢谢。」', '「ありがとう。」', false],
    ]);
    expect(shown('「おやすみなさい。」', false)).toEqual([['「おやすみなさい。」', null, true]]);
  });
});

describe('parseBilingual:流式时正在写的那行', () => {
  it('一个字一个字写:写完的句子不再变,正在写的那句只往后长', () => {
    expect(firstUnstable(PAIRS)).toBeNull();
    expect(firstUnstable(MIXED)).toBeNull();
  });

  it('日语行开头还没有假名(「、汉字):先藏着,不当成一句新的中文台词;有假名了当待配的日语', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '「今日')).toEqual(done);
    expect(shown(head + '「今日は')).toEqual([...done, ['', '「今日は', false]]);
    expect(shown(head + '東京駅')).toEqual(done);
    expect(shown(head + '東京駅前で')).toEqual([...done, ['', '東京駅前で', false]]);
  });

  it('中文行开头写了假名(ぁ),不连累上面的日语变成「只有日语」', () => {
    expect(shown('「おはよう。」\n「早上好。」\n「ぁ……待って！」\n「ぁ')).toEqual([
      ['「早上好。」', '「おはよう。」', false],
      ['「ぁ', '「ぁ……待って！」', false],
    ]);
  });

  it('「……」写两遍:第一遍写完先藏着;第二遍开始写,第一遍就当日语,只显示一句', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '「……」\n')).toEqual(done);
    expect(shown(head + '「……」\n「…')).toEqual([...done, ['「…', '「……」', false]]);
  });

  it('是不是写了两遍还看不出来(下一行只写了开头的引号、只对上开头几个字):两行都先藏着,对不上了上一行照常显示', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '「……」\n「')).toEqual(done);
    expect(shown(head + '「……」\n「今')).toEqual([...done, ['「……」', null, false]]);
    // 两行中文碰巧同一个字开头:不先把上一行当日语
    expect(shown(head + '「真的？」\n「真')).toEqual(done);
    expect(shown(head + '「真的？」\n「真心')).toEqual([...done, ['「真的？」', null, false]]);
  });

  it('上一行是日语的中文时,下一行和它开头一样也不当写了两遍', () => {
    expect(shown('「うん、いいよ。」\n「好。」\n「好')).toEqual([['「好。」', '「うん、いいよ。」', false]]);
  });

  it('漏了中文、连着写两行日语:第二行假名攒够三个就当日语,上一行留在正文里', () => {
    const head = '「おはよう。」\n「早上好。」\n「今日は寒いね。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    // 还看不出来:按日中交替先当上一行的中文
    expect(shown(head + '「明日も')).toEqual([...done, ['「明日も', '「今日は寒いね。」', false]]);
    expect(shown(head + '「明日もきっと')).toEqual([
      ...done,
      ['「今日は寒いね。」', null, true],
      ['', '「明日もきっと', false],
    ]);
    expect(shown(head + '「明日もきっと寒いよ。」', false)).toEqual([
      ...done,
      ['「今日は寒いね。」', null, true],
      ['「明日もきっと寒いよ。」', null, true],
    ]);
  });

  it('夹了假名的中文:看得出是中文(简体字、「，」)就照中文显示;日语里引着的中文词还当日语', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '她想去卖ほうじ茶的那家店，')).toEqual([...done, ['她想去卖ほうじ茶的那家店，', null, false]]);
    expect(shown(head + '「『我们这边的人』って')).toEqual([...done, ['', '「『我们这边的人』って', false]]);
  });

  it('\\r\\n 只到了 \\r:这行已经写完,照写完的规则判', () => {
    const head = '「おはよう。」\r\n「早上好。」\r\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '「今夜は、よく歩いたね。你的腿，一定也很累了吧。」\r')).toEqual([
      ...done,
      ['', '「今夜は、よく歩いたね。」', false],
    ]);
  });

  it('分隔线照常显示,不当日语藏着', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '==')).toEqual([...done, ['==', null, false]]);
    expect(shown(head + '===\n')).toEqual([...done, ['===', null, false]]);
  });

  it('先中后日:日语不冒成一句空的待配句;再下面一行看出来了再挂', () => {
    const head = '「おかえり。」\n「欢迎回来。」\n她点了点头。\n';
    const done = [['「欢迎回来。」', '「おかえり。」', false]];
    // 写反了的还是下一对的开头,要看再下面一行:没看出来之前先藏着
    expect(shown(head + '彼女は頷')).toEqual([...done, ['她点了点头。', null, false]]);
    expect(shown(head + '彼女は頷いた。\n「')).toEqual([...done, ['她点了点头。', null, false]]);
    // 下面一行有假名:是下一对的日语,这行挂回上一句
    expect(shown(head + '彼女は頷いた。\n「あり')).toEqual([
      ...done,
      ['她点了点头。', '彼女は頷いた。', false],
      ['', '「あり', false],
    ]);
    // 下面一行是中文:日语是它的
    expect(shown(head + '彼女は笑った。\n她')).toEqual([
      ...done,
      ['她点了点头。', null, false],
      ['她', '彼女は笑った。', false],
    ]);
  });

  it('待配的日语也去掉混进来的中文句子;没写完时不先补收尾引号', () => {
    const head = '「おはよう。」\n「早上好。」\n';
    const done = [['「早上好。」', '「おはよう。」', false]];
    expect(shown(head + '「今夜は、よく歩いたね。你的腿')).toEqual([...done, ['', '「今夜は、よく歩いたね。', false]]);
    expect(shown(head + '「今夜は、よく歩いたね。你的腿，一定也很累了吧。」\n')).toEqual([
      ...done,
      ['', '「今夜は、よく歩いたね。」', false],
    ]);
  });

  it('回复的第一行:还没有假名、也看不出是中文的先藏着;看出来了照常显示', () => {
    expect(shown('「今日')).toEqual([]);
    expect(shown('「今日は')).toEqual([['', '「今日は', false]]);
    expect(shown('（窗外')).toEqual([]);
    expect(shown('（窗外，')).toEqual([['（窗外，', null, false]]);
    expect(shown('（她')).toEqual([['（她', null, false]]);
    expect(shown('Hello')).toEqual([['Hello', null, false]]);
  });

  it('中文照常一个字一个字出:纯中文的回复、双语回复里看得出是中文的行', () => {
    expect(shown('她笑了。\n「今天')).toEqual([
      ['她笑了。', null, false],
      ['「今天', null, false],
    ]);
    expect(shown('「おはよう。」\n「早上好。」\n她')).toEqual([
      ['「早上好。」', '「おはよう。」', false],
      ['她', null, false],
    ]);
  });
});
