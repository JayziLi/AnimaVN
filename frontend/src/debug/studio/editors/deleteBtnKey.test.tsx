/**
 * 右栏「点两下才删」的按钮(删除差分 / 删除构图 / 删除此情绪)要跟着选中的那一张换 key:
 * Safari / iPhone 点按钮不给焦点,onBlur 不会触发,按钮的「再点一下删除」只靠换 key 才清掉;
 * 不换的话第一下按了、改选另一张,再点一下就把新选的那张删了。
 * 前端测试跑在 node 里,没有 DOM:组件当普通函数调,在画出来的元素树里找按钮看它的 key。
 */
import type { ReactElement } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { PackSprite, SceneAsset, VoiceEmotion, VoiceProfile } from '../../lib/api';

// EmotionInspector 里有 useState:换成只给初值的(只画一次,不重画)
vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: (init: unknown) => [typeof init === 'function' ? (init as () => unknown)() : init, () => {}],
}));

const { DeleteBtn } = await import('../ui');
const { ArmedBtn } = await import('../profile/ArmedBtn');
const { SpriteInspector } = await import('./SpriteInspector');
const { CgInspector } = await import('./CgInspector');
const { EmotionInspector } = await import('./VoiceEditor');

/** 在元素树里找某种组件的元素(子组件不调,只翻 props 里的元素和数组) */
function findAll(node: unknown, type: unknown): ReactElement[] {
  const out: ReactElement[] = [];
  const walk = (n: unknown) => {
    if (Array.isArray(n)) {
      n.forEach(walk);
      return;
    }
    if (!n || typeof n !== 'object' || !('props' in n)) return;
    const el = n as ReactElement;
    if (el.type === type) out.push(el);
    Object.values(el.props as Record<string, unknown>).forEach(walk);
  };
  walk(node);
  return out;
}

const noop = () => {};
const sprite = (id: string, label: string) =>
  ({ id, pack_id: 'p', label, aliases: [], description: '', has_image: true, image_version: 1, sort: 0, enabled: true, face_scan: null }) as unknown as PackSprite;
const cg = (id: string, label: string) =>
  ({
    id,
    pack_id: 'p',
    kind: 'cg',
    label,
    aliases: [],
    description: '',
    has_file: true,
    mime: 'image/png',
    size: 1,
    file_version: 1,
    focus_x: 50,
    bgm_id: null,
    sort: 0,
    enabled: true,
    parent_id: null,
    source: 'cg',
  }) as unknown as SceneAsset;

describe('右栏「点两下才删」的按钮跟着选中的那一张换 key', () => {
  it('立绘:删除差分的按钮 key 是这张差分的 id', () => {
    const draw = (s: PackSprite) =>
      SpriteInspector({
        sprite: s,
        face: null,
        index: 2,
        total: 3,
        isDefault: false,
        layout: { zoom: 1, dx: 0, dy: 0, auto: true } as never,
        noFaces: false,
        onRename: async () => true,
        onPatch: noop,
        onEffect: noop,
        onPreview: noop,
        onMakeDefault: noop,
        onLayout: noop,
        onReplace: noop,
        onDelete: noop,
      });
    const smile = findAll(draw(sprite('smile', '微笑')), DeleteBtn);
    const angry = findAll(draw(sprite('angry', '生气')), DeleteBtn);
    expect(smile).toHaveLength(1);
    expect(smile[0].key).toBe('smile');
    expect(angry[0].key).toBe('angry');
  });

  it('CG:删除构图的按钮 key 是这张构图的 id', () => {
    const draw = (c: SceneAsset) =>
      CgInspector({
        cg: c,
        variants: [],
        thumb: c,
        index: 1,
        total: 2,
        variantId: null,
        emotions: [],
        focus: 50,
        FormsEditor: null,
        variantUploads: [],
        confirmDelete: false,
        onRename: async () => true,
        onPatch: noop,
        onFocus: noop,
        onPickVariant: noop,
        onAddVariant: noop,
        onRenameVariant: async () => true,
        onPatchVariant: noop,
        onReplaceVariant: noop,
        onDeleteVariant: noop,
        onReplace: noop,
        onDelete: noop,
      });
    const rain = findAll(draw(cg('rain', '雨天')), DeleteBtn);
    expect(rain).toHaveLength(1);
    expect(rain[0].key).toBe('rain');
    expect(findAll(draw(cg('beach', '海边')), DeleteBtn)[0].key).toBe('beach');
  });

  it('声音:删除此情绪的按钮 key 是这一行情绪的 id', () => {
    const emo = (id: string, label: string) =>
      ({ id, profile_id: 'v1', label, aliases: [], ref_path: '', prompt_text: '', aux_refs: [], emo_vector: null, sort: 0 }) as VoiceEmotion;
    const profile = {
      id: 'v1',
      name: '她的声音',
      aliases: [],
      connection_id: 'c1',
      gpt_weights: '',
      sovits_weights: '',
      ref_path: '',
      text_lang: 'zh',
      speed: 1,
      params: {},
      emotions: [emo('calm', '平静'), emo('angry', '生气')],
      card_count: 1,
    } as VoiceProfile;
    const draw = (e: VoiceEmotion, index: number) =>
      EmotionInspector({
        profile,
        connection: null,
        isIndex: false,
        emotion: e,
        index,
        refClip: null,
        refError: null,
        refLoading: false,
        preview: { playing: () => false, pos: () => 0 } as never,
        onPlayRef: noop,
        onRename: noop,
        onMakeDefault: noop,
        onDelete: noop,
        saveEmotion: async () => true,
        saveVoice: async () => true,
        seed: {} as never,
        notify: noop,
      });
    const calm = findAll(draw(profile.emotions[0], 0), ArmedBtn);
    expect(calm).toHaveLength(1);
    expect(calm[0].key).toBe('calm');
    expect(findAll(draw(profile.emotions[1], 1), ArmedBtn)[0].key).toBe('angry');
  });
});
