import { describe, expect, it } from 'vitest';
import { cleanSpeech } from './voice';

describe('cleanSpeech leaves a pause where a corner quote opens mid-sentence', () => {
  it('keeps the words on either side of the quote apart, so に and あ do not slur into "nya"', () => {
    expect(cleanSpeech('「たびに『あ、今日も…』」')).toBe('たびに、あ、今日も…');
    expect(cleanSpeech('たびに「あ」')).toBe('たびに、あ');
  });

  it('adds no pause at the start of a line or after punctuation that already pauses', () => {
    expect(cleanSpeech('『あ、今日も』')).toBe('あ、今日も');
    expect(cleanSpeech('ねえ、『あ』')).toBe('ねえ、あ');
    expect(cleanSpeech('たびに「『あ』」')).toBe('たびに、あ');
  });

  it('sees the words as neighbours once an action in between is gone', () => {
    expect(cleanSpeech('たびに（笑）『あ』')).toBe('たびに、あ');
  });

  it('keeps two quotes in a row apart', () => {
    expect(cleanSpeech('『あ』『い』')).toBe('あ、い');
  });

  it('still just drops other quotes: Chinese “scare quotes” should not gain a pause', () => {
    expect(cleanSpeech('这就是所谓的“恋爱”吧')).toBe('这就是所谓的恋爱吧');
    expect(cleanSpeech('他说"你好"')).toBe('他说你好');
  });
});
