import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { DecisionConnection } from '../../lib/api';
import type { JevDecision, JevKinds } from '../../plugins/jev';
import type { JevTrial } from '../../plugins/jevRun';
import { DecisionConnections, type DecisionControls } from './DecisionConnections';
import { TrialCards, lineChips } from './TrialCards';

const ALL: JevKinds = { sprite: true, bg: true, bgm: true, cg: true, player: true };

const dec = (over: Partial<JevDecision>): JevDecision => ({
  index: 0,
  speaker: null,
  emotion: null,
  bg: null,
  bgm: null,
  confidence: {},
  ...over,
});

describe('lineChips', () => {
  it('换了的带箭头和把握,没过门槛的变淡', () => {
    expect(
      lineChips(dec({ speaker: 'char', emotion: '微笑', bg: '食堂', confidence: { speaker: 0.95, emotion: 0.74, bg: 0.92 }, near: { bgm: ['紧张', 0.3] } }), ALL),
    ).toEqual([
      { text: '角色 0.95' },
      { text: '微笑 0.74' },
      { text: '场景 → 食堂 0.92' },
      { text: 'BGM 紧张 0.30', faint: true },
    ]);
  });

  it('说话人没过门槛时写「角色」,另一个淡的写判的那个', () => {
    expect(lineChips(dec({ speaker: 'char', confidence: { speaker: 0.5 }, near: { speaker: ['user', 0.5] } }), ALL)).toEqual([
      { text: '角色' },
      { text: '玩家 0.50', faint: true },
    ]);
  });

  it('只显示交给 Decision 的那几路', () => {
    const onlyBg: JevKinds = { sprite: false, bg: true, bgm: false, cg: false, player: false };
    expect(lineChips(dec({ speaker: 'char', emotion: '微笑', bg: '食堂', confidence: { bg: 0.9 } }), onlyBg)).toEqual([
      { text: '场景 → 食堂 0.90' },
    ]);
  });
});

describe('TrialCards', () => {
  it('每句一张卡,没判成的写原因', () => {
    const trial: JevTrial = {
      lines: [
        { index: 0, text: '两人走进了食堂。', speaker: null, decision: dec({ bg: '食堂', confidence: { bg: 0.92 } }) },
        { index: 1, text: '「哇,今天有咖喱!」', speaker: '星绘', decision: 'failed' },
      ],
      stats: { kinds: ['bg'], lines: 2, requests: 1, tokens: 1234, maxMs: 300, failed: 1, error: 'HTTP 429: rate limit' },
      ms: 300,
    } as JevTrial;
    const html = renderToStaticMarkup(<TrialCards trial={trial} kinds={ALL} connectionName="Jev 官方" />);
    expect(html).toContain('2 句 · 1 次请求 · 0.30 秒 · 1,234 token · Jev 官方');
    expect(html).toContain('两人走进了食堂。');
    expect(html).toContain('场景 → 食堂 0.92');
    expect(html).toContain('没判成:HTTP 429: rate limit');
  });
});

const conn = (over: Partial<DecisionConnection>): DecisionConnection => ({
  id: 'a',
  name: 'Jev 官方',
  format: 'systemone',
  url: '',
  model: '',
  default_url: 'https://api.typesafe.ai/v1/systemone',
  default_model: 'jev-latest',
  has_key: true,
  env: false,
  current: true,
  ...over,
});

const controls = (list: DecisionConnection[] | null): DecisionControls => ({
  list,
  create: async () => conn({}),
  update: async () => {},
  remove: async () => {},
  setKey: async () => {},
  setCurrent: async () => {},
  test: async () => ({ ms: 1 }),
});

describe('DecisionConnections', () => {
  it('列出连接,当前那条写「当前使用」、别的有「设为默认」,当前那条的表单展开', () => {
    const html = renderToStaticMarkup(
      <DecisionConnections c={controls([conn({}), conn({ id: 'b', name: 'Google 反代', format: 'google', current: false })])} notify={() => {}} />,
    );
    expect(html).toContain('Jev 官方');
    expect(html).toContain('Google 反代');
    expect(html).toContain('System One');
    expect(html).toContain('当前使用');
    expect(html).toContain('设为默认');
    // 表单和对话模型的连接表单一样:名称 / 类型 / Base URL / API Key / 模型名
    for (const t of ['名称', '类型', 'Base URL', 'API Key', '模型名']) expect(html).toContain(t);
    expect(html).toContain('https://api.typesafe.ai/v1/systemone'); // 地址框的占位
    expect(html).toContain('+ 新建连接');
  });

  it('环境变量那条只读', () => {
    const html = renderToStaticMarkup(<DecisionConnections c={controls([conn({ id: 'env', env: true, name: 'Jev(环境变量)' })])} notify={() => {}} />);
    expect(html).toContain('来自后端环境变量 JEV_API_KEY');
    expect(html).not.toContain('设为当前');
  });

  it('后端是旧版时说一句', () => {
    expect(renderToStaticMarkup(<DecisionConnections c={controls(null)} notify={() => {}} />)).toContain('重启后端');
  });
});
