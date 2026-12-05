import { describe, expect, it } from 'vitest';
import type { DecisionConnection } from '../lib/api';
import { DECISION_TEMPLATES, FORMAT_DEFAULTS, FORMAT_LABEL, canSave, looksLikeUrl, templateInput, uniqueName } from './decisionConnections';

const conn = (name: string): DecisionConnection => ({
  id: name,
  name,
  format: 'systemone',
  url: '',
  model: '',
  default_url: 'https://api.typesafe.ai/v1/systemone',
  default_model: 'jev-latest',
  has_key: false,
  env: false,
  current: false,
});

describe('decision connections', () => {
  it('每种格式都有名字', () => {
    expect(FORMAT_LABEL).toEqual({ systemone: 'System One', google: 'Google', openai: 'OpenAI' });
  });

  it('每种格式都知道官方地址(新建时地址框的提示,不用借别的连接)', () => {
    expect(FORMAT_DEFAULTS.google.url).toBe('https://generativelanguage.googleapis.com/v1beta/decisions');
    expect(FORMAT_DEFAULTS.openai.model).toBe('gpt-6-luna');
    expect(FORMAT_DEFAULTS.systemone).toEqual({ url: 'https://api.typesafe.ai/v1/systemone', model: 'jev-latest' });
  });

  it('模板覆盖三种格式,官方的地址和模型名留空', () => {
    const byId = Object.fromEntries(DECISION_TEMPLATES.map((t) => [t.id, t]));
    expect(byId.jev).toMatchObject({ name: 'Jev 官方', format: 'systemone', url: '', model: '' });
    expect(byId.google).toMatchObject({ format: 'google', url: '', model: '' });
    expect(byId.openai).toMatchObject({ format: 'openai', url: '', model: '' });
    expect(byId.openrouter).toMatchObject({ format: 'systemone', url: 'https://openrouter.ai/api/v1/systemone' });
    expect(byId.alibaba.needUrl).toBe(true);
  });

  it('同名的自动加序号', () => {
    expect(uniqueName('Jev 官方', [])).toBe('Jev 官方');
    expect(uniqueName('Jev 官方', [conn('Jev 官方')])).toBe('Jev 官方 2');
    expect(uniqueName('Jev 官方', [conn('Jev 官方'), conn('Jev 官方 2')])).toBe('Jev 官方 3');
  });

  it('从模板拿到新建用的表单', () => {
    const t = DECISION_TEMPLATES.find((x) => x.id === 'openrouter')!;
    expect(templateInput(t, [conn('OpenRouter')])).toEqual({
      name: 'OpenRouter 2',
      format: 'systemone',
      url: 'https://openrouter.ai/api/v1/systemone',
      model: 'typesafe/jev-1.14',
    });
  });

  it('地址要像网址;要填地址的模板没填不能存', () => {
    expect(looksLikeUrl('https://x.example.com/v1')).toBe(true);
    expect(looksLikeUrl('x.example.com')).toBe(false);
    const ali = DECISION_TEMPLATES.find((x) => x.id === 'alibaba')!;
    expect(canSave({ name: 'a', format: 'systemone', url: '', model: '' }, ali)).toBe(false);
    expect(canSave({ name: 'a', format: 'systemone', url: 'https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone', model: '' }, ali)).toBe(true);
    expect(canSave({ name: ' ', format: 'systemone', url: '', model: '' })).toBe(false);
    expect(canSave({ name: 'a', format: 'systemone', url: 'bad', model: '' })).toBe(false);
    expect(canSave({ name: 'a', format: 'google', url: '', model: '' })).toBe(true);
  });
});
