import type { DecisionConnection, DecisionConnectionInput, DecisionFormat } from '../lib/api';

/**
 * Decision 模型的连接(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md):
 * 三种格式的名字、新建用的模板、表单的检查。连接本身存在后端(/api/annotate/connections)。
 */

export const FORMATS: readonly DecisionFormat[] = ['systemone', 'google', 'openai'];

export const FORMAT_LABEL: Record<DecisionFormat, string> = {
  systemone: 'System One',
  google: 'Google',
  openai: 'OpenAI',
};

/** 三种格式的官方地址和默认模型名(和后端 app/annotate/formats.py 的 DEFAULTS 一样):地址 / 模型名框空着时的提示 */
export const FORMAT_DEFAULTS: Record<DecisionFormat, { url: string; model: string }> = {
  systemone: { url: 'https://api.typesafe.ai/v1/systemone', model: 'jev-latest' },
  google: { url: 'https://generativelanguage.googleapis.com/v1beta/decisions', model: 'gemini-decision-1' },
  openai: { url: 'https://api.openai.com/v1/decisions', model: 'gpt-6-luna' },
};

export interface DecisionTemplate {
  id: string;
  name: string;
  format: DecisionFormat;
  /** 空 = 这种格式的官方地址 */
  url: string;
  model: string;
  /** 地址必须自己填(比如阿里百炼的地址里带工作空间 ID) */
  needUrl?: boolean;
  /** 地址框的占位提示 */
  urlHint?: string;
}

export const DECISION_TEMPLATES: readonly DecisionTemplate[] = [
  { id: 'jev', name: 'Jev 官方', format: 'systemone', url: '', model: '' },
  { id: 'openrouter', name: 'OpenRouter', format: 'systemone', url: 'https://openrouter.ai/api/v1/systemone', model: 'typesafe/jev-1.14' },
  {
    id: 'alibaba',
    name: '阿里百炼',
    format: 'systemone',
    url: '',
    model: 'decision-model',
    needUrl: true,
    urlHint: 'https://<工作空间ID>.<地域>.maas.aliyuncs.com/compatible-mode/v1/systemone',
  },
  { id: 'google', name: 'Google 官方', format: 'google', url: '', model: '' },
  { id: 'openai', name: 'OpenAI 官方', format: 'openai', url: '', model: '' },
  { id: 'custom', name: '自定义', format: 'systemone', url: '', model: '' },
];

export function uniqueName(base: string, list: readonly DecisionConnection[]): string {
  const names = new Set(list.map((c) => c.name));
  if (!names.has(base)) return base;
  let n = 2;
  while (names.has(`${base} ${n}`)) n += 1;
  return `${base} ${n}`;
}

export function templateInput(t: DecisionTemplate, list: readonly DecisionConnection[]): DecisionConnectionInput {
  return { name: uniqueName(t.name, list), format: t.format, url: t.url, model: t.model };
}

export const looksLikeUrl = (v: string) => /^https?:\/\/[^/\s]+/.test(v.trim());

/** 表单能不能存:名字不空、地址空着或像网址、要填地址的模板填了 */
export function canSave(input: DecisionConnectionInput, template?: DecisionTemplate): boolean {
  const url = input.url.trim();
  if (!input.name.trim()) return false;
  if (url && !looksLikeUrl(url)) return false;
  if (template?.needUrl && !url) return false;
  return true;
}
