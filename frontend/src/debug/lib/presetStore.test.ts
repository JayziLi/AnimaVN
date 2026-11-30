/**
 * 预设原样进出:酒馆预设里我们不认识的键 —— 根上的 assistant_prefill / names_behavior……、
 * extensions 里的正则 / 酒馆助手 / SPreset、块上的 enabled / tooltip —— 导入、存库、读回、导出一圈
 * 都要原样回来。这些键的行为一个都没做,只保证别丢:玩家从酒馆搬过来再导回去,东西还在。
 */
/// <reference types="node" />
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { StoredPreset, StoredPresetPayload } from './api';
import { parsePreset } from './presetParser';
import { presetFromStored, presetToFileJson, presetToStored } from './presetStore';

/** 假装过一趟后端:几个 JSON 列原样存、原样回 */
function throughBackend(payload: StoredPresetPayload): StoredPreset {
  return { ...JSON.parse(JSON.stringify(payload)), id: 'p1', created_at: '', updated_at: '' };
}

/** 导入文件 → 存库 → 读回 → 再保存一次 → 读回 → 导出。和玩家「导入、打开、保存、导出」走同一串函数 */
function roundTrip(file: unknown, name = '样本'): Record<string, unknown> {
  const imported = throughBackend(presetToStored(parsePreset(JSON.stringify(file), name), -1, []));
  const saved = throughBackend(presetToStored(presetFromStored(imported), -1, []));
  return JSON.parse(presetToFileJson(presetToStored(presetFromStored(saved), -1, [])));
}

const FILE = {
  prompts: [
    {
      identifier: 'main',
      name: 'Main Prompt',
      role: 'system',
      content: '你是{{char}}',
      system_prompt: true,
      marker: false,
      enabled: true,
      tooltip: '这块别动',
      injection_position: 0,
      injection_depth: 4,
      injection_order: 100,
      injection_trigger: [],
      forbid_overrides: false,
    },
    { identifier: 'chatHistory', name: 'Chat History', system_prompt: true, marker: true, enabled: false },
  ],
  prompt_order: [
    {
      character_id: 100001,
      order: [
        { identifier: 'main', enabled: true },
        { identifier: 'chatHistory', enabled: true },
      ],
    },
  ],
  temperature: 1,
  openai_max_context: 200000,
  assistant_prefill: '好的,',
  assistant_impersonation: '',
  continue_prefill: true,
  names_behavior: 0,
  wrap_in_quotes: false,
  continue_nudge_prompt: '[Continue your last message without repeating its original content.]',
  impersonation_prompt: "[Write your next reply from the point of view of {{user}}.]",
  continue_postfix: ' ',
  new_group_chat_prompt: '[Start a new group chat. Group members: {{group}}]',
  extensions: {
    regex_scripts: [
      {
        id: 'r1',
        scriptName: '去掉思考',
        findRegex: '/<think>[\\s\\S]*?<\\/think>/g',
        replaceString: '',
        placement: [2],
        disabled: false,
      },
    ],
    SPreset: { ChatSquash: { enabled: false } },
    tavern_helper: { scripts: [{ name: '状态栏', content: 'console.log(1)' }], variables: { 好感: 0 } },
  },
};

describe('预设原样进出', () => {
  it('根上不认识的键(assistant_prefill、names_behavior……)导入再导出原样回来', () => {
    const out = roundTrip(FILE);
    for (const key of [
      'assistant_prefill',
      'assistant_impersonation',
      'continue_prefill',
      'names_behavior',
      'wrap_in_quotes',
      'continue_nudge_prompt',
      'impersonation_prompt',
      'continue_postfix',
      'new_group_chat_prompt',
    ]) {
      expect(out[key], key).toEqual(FILE[key as keyof typeof FILE]);
    }
  });

  it('extensions 整段(正则、酒馆助手、SPreset)导入再导出原样回来', () => {
    expect(roundTrip(FILE).extensions).toEqual(FILE.extensions);
  });

  it('块上的 enabled / tooltip 导入再导出原样回来', () => {
    const blocks = roundTrip(FILE).prompts as Record<string, unknown>[];
    expect(blocks[0]).toMatchObject({ identifier: 'main', enabled: true, tooltip: '这块别动' });
    expect(blocks[1]).toMatchObject({ identifier: 'chatHistory', enabled: false });
  });

  it('编排组上的扩展数据(小白X 的 xiaobai_ext)导入再导出原样回来,保存当前组的开关时也不丢', () => {
    const ext = { scheduledTasks: [{ name: '定时', commands: 'x' }], regexBindings: null };
    const file = { ...FILE, prompt_order: [{ ...FILE.prompt_order[0], xiaobai_ext: ext }] };
    expect((roundTrip(file).prompt_order as Record<string, unknown>[])[0].xiaobai_ext).toEqual(ext);

    // 当前组 = 第 0 组,开关以左栏为准写回,组上的扩展数据跟着
    const preset = parsePreset(JSON.stringify(file), '样本');
    const stored = presetToStored(preset, 0, [{ identifier: 'main', enabled: false }]);
    expect(stored.prompt_order[0]).toEqual({
      xiaobai_ext: ext,
      character_id: 100001,
      order: [{ identifier: 'main', enabled: false }],
    });
  });

  it('原样带着的键不混进采样参数,块上认得的字段照旧', () => {
    const preset = parsePreset(JSON.stringify(FILE), '样本');
    expect(preset.params).toEqual({ temperature: 1, openai_max_context: 200000 });
    expect(preset.prompts[0].content).toBe('你是{{char}}');
    expect(preset.prompts[0].extra).toEqual({ enabled: true, tooltip: '这块别动' });
    expect(preset.prompts[1].extra).toEqual({ enabled: false });
  });

  it('认得的键以我们为准:文件里的 name 不盖预设名,改过的块内容不被原样键盖回去', () => {
    const preset = parsePreset(JSON.stringify({ ...FILE, name: '文件里的旧名' }), '导入时的名字');
    const edited = {
      ...preset,
      name: '改过的名字',
      prompts: preset.prompts.map((p) => (p.identifier === 'main' ? { ...p, content: '改过的正文' } : p)),
    };
    const out = JSON.parse(presetToFileJson(presetToStored(edited, -1, [])));
    expect(out.name).toBe('改过的名字');
    expect(out.prompts[0]).toMatchObject({ content: '改过的正文', tooltip: '这块别动' });
  });

  it('没被选中的模型名也原样带着', () => {
    const out = roundTrip({ ...FILE, custom_model: '', openai_model: 'gpt-4o', claude_model: 'claude-x' });
    expect(out).toMatchObject({ custom_model: '', openai_model: 'gpt-4o', claude_model: 'claude-x' });
  });

  it('有值的代理地址 / 密码 / 自定义接口不收(酒馆导入时默认也是删掉),空的照样带着', () => {
    const out = roundTrip({
      ...FILE,
      custom_url: 'https://relay.example/v1',
      proxy_password: 'pw',
      reverse_proxy: '',
      vertexai_region: 'us-central1',
    });
    expect(out).not.toHaveProperty('custom_url');
    expect(out).not.toHaveProperty('proxy_password');
    expect(out).not.toHaveProperty('vertexai_region');
    expect(out.reverse_proxy).toBe('');
  });

  it('老库里的预设(没有原样带着的键)读回再保存,内容不变', () => {
    const old: StoredPresetPayload = {
      name: '老预设',
      prompts: [
        {
          identifier: 'main',
          name: '主提示词',
          role: 'system',
          content: '正文',
          marker: false,
          system_prompt: true,
          injection_position: 0,
          injection_depth: 4,
          injection_order: 100,
          injection_trigger: [],
          forbid_overrides: false,
        },
      ],
      prompt_order: [{ character_id: 100000, order: [{ identifier: 'main', enabled: true }] }],
      formats: {
        wi_format: '{0}',
        scenario_format: '[Circumstances and context of the dialogue: {{scenario}}]',
        personality_format: "[{{char}}'s personality: {{personality}}]",
        group_nudge_prompt: '[Write the next reply only as {{char}}.]',
        new_chat_prompt: '[Start a new Chat]',
        new_example_chat_prompt: '[Start a new Chat]',
      },
      params: { temperature: 0.8, anima_context_off: true },
      squash_system_messages: true,
    };
    expect(presetToStored(presetFromStored(throughBackend(old)), -1, [])).toEqual(old);
  });
});

// ── 真实预设:桌面「角色素材\_首次导入测试\预设」的 16 套,导入导出一圈逐键对照 ──

const KIT =
  process.env.PRESET_IMPORT_KIT ?? join(homedir(), 'Desktop', '角色素材', '_首次导入测试', '预设');

// 和 presetParser.ts 里的 SENSITIVE_KEYS 是同一份(照酒馆 openai.js 的 sensitiveFields)
const SENSITIVE = new Set([
  'reverse_proxy',
  'proxy_password',
  'custom_url',
  'custom_include_body',
  'custom_exclude_body',
  'custom_include_headers',
  'vertexai_region',
  'vertexai_express_project_id',
  'azure_base_url',
  'azure_deployment_name',
  'workers_ai_account_id',
]);

function walk(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return walk(p);
    return name.endsWith('.json') ? [p] : [];
  });
}

const kitFiles = walk(KIT);

describe.skipIf(kitFiles.length === 0)(`真实预设导入再导出 (${kitFiles.length} 套)`, () => {
  for (const file of kitFiles) {
    it(file.slice(KIT.length + 1), () => {
      const raw = JSON.parse(readFileSync(file, 'utf-8').replace(/^﻿/, '')) as Record<string, unknown>;
      const out = roundTrip(raw);
      for (const [key, value] of Object.entries(raw)) {
        if (key === 'prompts') {
          // 块上缺的字段我们会补默认值(injection_order: 100 之类),所以只要求原来有的键都在、值不变
          const outBlocks = out.prompts as Record<string, unknown>[];
          (value as Record<string, unknown>[]).forEach((block, i) => {
            for (const [k, v] of Object.entries(block)) expect(outBlocks[i][k], `prompts[${i}].${k}`).toEqual(v);
          });
        } else if (SENSITIVE.has(key) && value) {
          expect(out, key).not.toHaveProperty(key);
        } else {
          expect(out[key], key).toEqual(value);
        }
      }
    });
  }
});
