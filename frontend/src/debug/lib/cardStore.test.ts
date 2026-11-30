/**
 * 卡导出成 JSON 时 spec / spec_version 要对得上:V3 的卡写 chara_card_v3 配 3.0,
 * 别写出「chara_card_v3 + 2.0」这种两头不一样的文件。
 */
import { describe, expect, it } from 'vitest';
import { EMPTY_CARD, type TavernCard } from './cardParser';
import { cardToFileJson } from './cardStore';

const card = (spec: string): TavernCard => ({ ...EMPTY_CARD, name: '星绘', spec, sourceChunk: 'db', avatar: null });
const exported = (spec: string) => JSON.parse(cardToFileJson(card(spec), null));

describe('卡导出 JSON 的 spec / spec_version', () => {
  it('V3 的卡写 chara_card_v3 配 3.0', () => {
    expect(exported('chara_card_v3')).toMatchObject({ spec: 'chara_card_v3', spec_version: '3.0' });
  });

  it('V2 的卡写 chara_card_v2 配 2.0', () => {
    expect(exported('chara_card_v2')).toMatchObject({ spec: 'chara_card_v2', spec_version: '2.0' });
  });

  it('spec 是空的按 V2 写', () => {
    expect(exported('')).toMatchObject({ spec: 'chara_card_v2', spec_version: '2.0' });
  });

  it('字段照样写在 data 里', () => {
    expect(exported('chara_card_v3').data).toMatchObject({ name: '星绘' });
  });
});
