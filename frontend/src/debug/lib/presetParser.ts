/**
 * SillyTavern Chat Completion 预设解析。
 *
 * 预设是两层结构,别搞混:
 *   prompts[]      — 块库,无序,可能有几十个块躺在里面从来没被用过
 *   prompt_order[] — 实际编排,按 character_id 分组,每项 {identifier, enabled}
 * 只有出现在 prompt_order 里且 enabled 的块才会进入最终请求。
 *
 * 块本身分两类:
 *   marker: true   — 占位符(charDescription / chatHistory / scenario ...),
 *                    没有 content,运行时由宿主填入真实内容
 *   marker: false  — 真实文本块,带 role + content
 */

export type PromptRole = 'system' | 'user' | 'assistant';

export interface PresetPrompt {
  identifier: string;
  name: string;
  role: PromptRole;
  content: string;
  marker: boolean;
  systemPrompt: boolean;
  /** 0 = 相对位置(按 order 排),1 = 绝对深度(插进聊天记录里倒数第 N 条前) */
  injectionPosition: number;
  injectionDepth: number;
  /** 同一深度里的先后:数大的在前。酒馆默认 100 */
  injectionOrder: number;
  /** 只在这几种生成方式下生效(normal / continue / swipe / regenerate …)。空 = 都生效 */
  injectionTrigger: string[];
  /** 卡自带的 system_prompt / post_history_instructions 能否覆盖这一块 */
  forbidOverrides: boolean;
  /**
   * 块上我们不认识的键(酒馆块自带的 enabled、作者写的 tooltip……)。不读、不用,只原样带着,
   * 存库和导出时写回块上 —— 不然导入一趟再导回酒馆就丢了。没有多余键的块不带这个字段
   */
  extra?: Record<string, unknown>;
}

export interface PresetOrderEntry {
  identifier: string;
  enabled: boolean;
}

export interface PresetOrderGroup {
  characterId: number;
  order: PresetOrderEntry[];
  /** 编排组上我们不认识的键(有的扩展把自己的数据挂在这,比如小白X 的 xiaobai_ext)。只原样带着 */
  extra?: Record<string, unknown>;
}

export interface PresetFormats {
  wi_format: string;
  scenario_format: string;
  personality_format: string;
  group_nudge_prompt: string;
  new_chat_prompt: string;
  new_example_chat_prompt: string;
}

export interface TavernPreset {
  name: string;
  prompts: PresetPrompt[];
  orderGroups: PresetOrderGroup[];
  formats: PresetFormats;
  /** 采样参数,只做展示,不参与组装 */
  params: Record<string, number | string | boolean>;
  /** 是否把相邻的 system 消息合并成一条 */
  squashSystemMessages: boolean;
  /**
   * 预设根上我们不认识的键:extensions(预设正则、酒馆助手、SPreset)、assistant_prefill、
   * names_behavior、continue_nudge_prompt……这些的行为现在一个都没做,只原样带着:
   * 存库时并进 params(后端那一列本来就是「根上剩下的键」),导出时摊回根上,在酒馆里打开还是原样
   */
  extra?: Record<string, unknown>;
}

const DEFAULT_FORMATS: PresetFormats = {
  wi_format: '{0}',
  scenario_format: '[Circumstances and context of the dialogue: {{scenario}}]',
  personality_format: "[{{char}}'s personality: {{personality}}]",
  group_nudge_prompt: '[Write the next reply only as {{char}}.]',
  new_chat_prompt: '[Start a new Chat]',
  new_example_chat_prompt: '[Start a new Chat]',
};

/** 这些 marker 是酒馆内置的,组装时要展开成真实内容 */
export const KNOWN_MARKERS = new Set([
  'charDescription',
  'charPersonality',
  'scenario',
  'personaDescription',
  'dialogueExamples',
  'chatHistory',
  'worldInfoBefore',
  'worldInfoAfter',
]);

/** 展示用的中文名 */
export const MARKER_LABELS: Record<string, string> = {
  charDescription: '角色描述',
  charPersonality: '角色性格',
  scenario: '场景',
  personaDescription: '玩家人设',
  dialogueExamples: '示例对话',
  chatHistory: '对话历史',
  worldInfoBefore: '世界书(前)',
  worldInfoAfter: '世界书(后)',
};

const SAMPLING_KEYS = [
  'temperature',
  'top_p',
  'top_k',
  'top_a',
  'min_p',
  'frequency_penalty',
  'presence_penalty',
  'repetition_penalty',
  'openai_max_context',
  'openai_max_tokens',
  'seed',
  // 我们自己的:上下文预算关掉(不截断)。酒馆不认这个键,导出过去会被忽略
  'anima_context_off',
];

const MODEL_KEYS = ['custom_model', 'openai_model', 'claude_model', 'deepseek_model'];

/** 块上我们自己会读、会写的键;其余的进 extra 原样带着 */
const PROMPT_KEYS = new Set([
  'identifier',
  'name',
  'role',
  'content',
  'marker',
  'system_prompt',
  'injection_position',
  'injection_depth',
  'injection_order',
  'injection_trigger',
  'forbid_overrides',
]);

/**
 * 根上我们自己会读、会写的键(采样参数和模型名另算:读进 params 的才算)。
 * name 也在里面:导出时写的是预设现在的名字,文件里旧的 name 不能带着去盖它
 */
const ROOT_KEYS = new Set([
  'name',
  'prompts',
  'prompt_order',
  'squash_system_messages',
  ...Object.keys(DEFAULT_FORMATS),
]);

/**
 * 代理地址、代理密码、自定义接口这些(照酒馆 openai.js 的 sensitiveFields)。
 * 酒馆导入预设时有值就弹窗问,默认按钮是删掉;我们这里没有弹窗,就按默认删掉 ——
 * 连接是在我们自己的连接设置里配的,这几个键用不上,带着反而会在分享预设时把别人的中转地址、密码传出去。
 * 空值照样带着,和酒馆一样
 */
const SENSITIVE_KEYS = new Set([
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

function asString(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : fallback;
}

function asRole(v: unknown): PromptRole {
  return v === 'user' || v === 'assistant' ? v : 'system';
}

/**
 * obj 里 known 不认的键,原样挑出来;一个都没有就是 undefined。
 * 用 fromEntries 建对象:文件里真有个叫 __proto__ 的键,也只是一个普通键,不会改到原型上去
 */
function leftovers(obj: Record<string, unknown>, known: (key: string) => boolean): Record<string, unknown> | undefined {
  const entries = Object.entries(obj).filter(([key]) => !known(key));
  return entries.length > 0 ? Object.fromEntries(entries) : undefined;
}

export function parsePreset(json: string, fallbackName: string): TavernPreset {
  const raw: unknown = JSON.parse(json);
  if (!raw || typeof raw !== 'object') throw new Error('预设内容不是一个对象');
  const root = raw as Record<string, unknown>;

  if (!Array.isArray(root.prompts)) {
    throw new Error('预设里没有 prompts 数组 —— 这可能是 Text Completion 预设,当前只支持 Chat Completion 预设');
  }

  // 数组里混进 null / 数字(手改坏的文件):跳过那一项,别让整个导入报一句看不懂的 TypeError
  const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null;
  const prompts: PresetPrompt[] = root.prompts.filter(isObj).map((p) => {
    const extra = leftovers(p, (key) => PROMPT_KEYS.has(key));
    return {
      identifier: asString(p.identifier),
      name: asString(p.name, '(未命名)'),
      role: asRole(p.role),
      content: asString(p.content),
      marker: p.marker === true,
      systemPrompt: p.system_prompt === true,
      injectionPosition: typeof p.injection_position === 'number' ? p.injection_position : 0,
      injectionDepth: typeof p.injection_depth === 'number' ? p.injection_depth : 4,
      injectionOrder: typeof p.injection_order === 'number' ? p.injection_order : 100,
      injectionTrigger: Array.isArray(p.injection_trigger)
        ? p.injection_trigger.filter((t): t is string => typeof t === 'string')
        : [],
      forbidOverrides: p.forbid_overrides === true,
      ...(extra ? { extra } : {}),
    };
  });

  const orderGroups: PresetOrderGroup[] = Array.isArray(root.prompt_order)
    ? root.prompt_order.filter(isObj).map((g) => {
        const extra = leftovers(g, (key) => key === 'character_id' || key === 'order');
        return {
          characterId: typeof g.character_id === 'number' ? g.character_id : 0,
          order: Array.isArray(g.order)
            ? g.order.filter(isObj).map((o) => ({
                identifier: asString(o.identifier),
                enabled: o.enabled !== false,
              }))
            : [],
          ...(extra ? { extra } : {}),
        };
      })
    : [];

  const params: Record<string, number | string | boolean> = {};
  for (const key of SAMPLING_KEYS) {
    const v = root[key];
    if (typeof v === 'number' || typeof v === 'string' || typeof v === 'boolean') {
      params[key] = v;
    }
  }
  // 模型名单独挑出来,不同 provider 存在不同键里
  for (const key of MODEL_KEYS) {
    const v = root[key];
    if (typeof v === 'string' && v) {
      params[key] = v;
      break;
    }
  }

  // 剩下的根键原样带着:没读进 params 的采样参数 / 模型名(值的类型不对、没被选中的那几个)也算在里面,
  // 这样 params 和 extra 不会有同一个键,存库时并在一起也不会互相盖
  const extra = leftovers(
    root,
    (key) =>
      ROOT_KEYS.has(key) ||
      Object.prototype.hasOwnProperty.call(params, key) ||
      (SENSITIVE_KEYS.has(key) && Boolean(root[key])),
  );

  return {
    name: fallbackName,
    prompts,
    orderGroups,
    formats: {
      wi_format: asString(root.wi_format, DEFAULT_FORMATS.wi_format),
      scenario_format: asString(root.scenario_format, DEFAULT_FORMATS.scenario_format),
      personality_format: asString(root.personality_format, DEFAULT_FORMATS.personality_format),
      group_nudge_prompt: asString(root.group_nudge_prompt, DEFAULT_FORMATS.group_nudge_prompt),
      new_chat_prompt: asString(root.new_chat_prompt, DEFAULT_FORMATS.new_chat_prompt),
      new_example_chat_prompt: asString(
        root.new_example_chat_prompt,
        DEFAULT_FORMATS.new_example_chat_prompt,
      ),
    },
    params,
    squashSystemMessages: root.squash_system_messages === true,
    ...(extra ? { extra } : {}),
  };
}

/**
 * 选用哪一组编排。酒馆按当前角色 id 查,查不到退回 100000(default)。
 * 我们没有对应的角色 id,所以默认取「非 default 的最后一组」——
 * 那通常就是作者实际在用的那份,default 往往是没动过的模板。
 */
export function pickDefaultOrderGroup(groups: PresetOrderGroup[]): PresetOrderGroup | null {
  if (groups.length === 0) return null;
  const nonDefault = groups.filter((g) => g.characterId !== 100000);
  return nonDefault.at(-1) ?? groups[0];
}

export function orderGroupLabel(group: PresetOrderGroup): string {
  return group.characterId === 100000
    ? `默认编排 (${group.characterId})`
    : `角色编排 (${group.characterId})`;
}

/**
 * 「新建预设」的骨架 —— 酒馆默认预设的那 10 个标准块,按同一顺序,全部启用。
 *
 * main / jailbreak 故意留空:骨架只是给个能跑的架子,正文让玩家自己写。
 * 空块组装时被记成「块内容为空」跳过,检查器里看得见,不是静默丢失。
 * 全部 systemPrompt: true —— 它们都是内置块,只能关不能删(规则同酒馆)。
 */
export function buildPresetSkeleton(name: string): TavernPreset {
  const text = (identifier: string, blockName: string): PresetPrompt => ({
    identifier,
    name: blockName,
    role: 'system',
    content: '',
    marker: false,
    systemPrompt: true,
    injectionPosition: 0,
    injectionDepth: 4,
    injectionOrder: 100,
    injectionTrigger: [],
    forbidOverrides: false,
  });
  const marker = (identifier: string): PresetPrompt => ({
    ...text(identifier, MARKER_LABELS[identifier] ?? identifier),
    marker: true,
  });

  // 顺序就是酒馆默认预设 prompt_order 的顺序
  const prompts: PresetPrompt[] = [
    text('main', '主提示词'),
    marker('worldInfoBefore'),
    marker('charDescription'),
    marker('charPersonality'),
    marker('scenario'),
    marker('worldInfoAfter'),
    marker('personaDescription'),
    marker('dialogueExamples'),
    marker('chatHistory'),
    text('jailbreak', 'Jailbreak 提示词'),
  ];

  return {
    name,
    prompts,
    orderGroups: [
      {
        characterId: 100000,
        order: prompts.map((p) => ({ identifier: p.identifier, enabled: true })),
      },
    ],
    formats: { ...DEFAULT_FORMATS },
    params: {},
    squashSystemMessages: false,
  };
}
