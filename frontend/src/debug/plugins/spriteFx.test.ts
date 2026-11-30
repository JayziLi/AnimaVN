import { describe, expect, it } from 'vitest';
import { TYPE_SOUNDS } from '../vn/typeSound';
import {
  FX_BUBBLES,
  FX_MOTIONS,
  FX_SOUNDS,
  MOTION_FRAMES,
  fxStep,
  fxSwapsInstantly,
  motionPlaying,
  normalizeEffect,
  startMotion,
} from './spriteFx';

describe('normalizeEffect', () => {
  it('keeps known ids and treats unknown ones as not set', () => {
    expect(normalizeEffect({ motion: 'hop', bubble: 'heart', sound: 'emo-heart' })).toEqual({
      motion: 'hop',
      bubble: 'heart',
      sound: 'emo-heart',
    });
    expect(normalizeEffect({ motion: 'spin', bubble: 'heart', sound: 'nope' })).toEqual({
      motion: null,
      bubble: 'heart',
      sound: null,
    });
  });

  it('is null when nothing usable is left', () => {
    expect(normalizeEffect(null)).toBeNull();
    expect(normalizeEffect(undefined)).toBeNull();
    expect(normalizeEffect({ motion: null, bubble: null, sound: null })).toBeNull();
    expect(normalizeEffect({ motion: 'x', bubble: 'y', sound: 'z' })).toBeNull();
  });
});

describe('catalogs', () => {
  it('every motion has keyframes', () => {
    for (const m of FX_MOTIONS) expect(MOTION_FRAMES[m.id], m.id).toBeDefined();
  });

  it('every bubble pairs with a sound in the list', () => {
    const sounds = new Set(FX_SOUNDS.map((s) => s.id));
    for (const b of FX_BUBBLES) expect(sounds.has(b.sound), b.id).toBe(true);
  });

  it('ids are unique and never collide with the "off" setting', () => {
    for (const list of [FX_MOTIONS, FX_BUBBLES, FX_SOUNDS, TYPE_SOUNDS]) {
      const ids = list.map((o) => o.id);
      expect(new Set(ids).size).toBe(ids.length);
    }
    expect(TYPE_SOUNDS.some((t) => t.id === 'off')).toBe(false);
  });
});

describe('fxStep:立绘层什么时候放切换特效', () => {
  const cue = { id: 3, target: 'smile:1' };

  it('要的那张图换上来了、没被盖住:放', () => {
    expect(fxStep(cue, 2, 'smile:1', false)).toBe('play');
  });

  it('没有要放的、这次已经处理过、图还没换上来:等', () => {
    expect(fxStep(null, 0, 'smile:1', false)).toBe('wait');
    expect(fxStep(cue, 3, 'smile:1', false)).toBe('wait');
    expect(fxStep(cue, 2, 'idle:1', false)).toBe('wait');
    // 盖着也一样先等:图没换上来之前还轮不到它
    expect(fxStep(cue, 2, 'idle:1', true)).toBe('wait');
  });

  it('这句有 CG 盖着立绘:轮到了也不放(动作、气泡、音效都不放)', () => {
    expect(fxStep(cue, 2, 'smile:1', true)).toBe('skip');
    // 跳过的那次算处理过了,CG 收起以后不补放
    expect(fxStep(cue, 3, 'smile:1', false)).toBe('wait');
  });
});

describe('fxSwapsInstantly:带特效的那次换表情不淡入(旧图不留在底下一起跳)', () => {
  const cue = (effect: { motion?: string | null; bubble?: string | null }) => ({ id: 3, target: 'smile:1', effect });

  it('带动作或气泡、换的正是它要的那张:直接换', () => {
    expect(fxSwapsInstantly(cue({ motion: 'hop' }), 2, 'smile:1', false, false)).toBe(true);
    expect(fxSwapsInstantly(cue({ bubble: FX_BUBBLES[0].id }), 2, 'smile:1', false, false)).toBe(true);
  });

  it('只有音效、已经放过、换的不是它、被 CG 盖着:照常淡入', () => {
    expect(fxSwapsInstantly(cue({}), 2, 'smile:1', false, false)).toBe(false);
    expect(fxSwapsInstantly(cue({ motion: 'hop' }), 3, 'smile:1', false, false)).toBe(false);
    expect(fxSwapsInstantly(cue({ motion: 'hop' }), 2, 'idle:1', false, false)).toBe(false);
    expect(fxSwapsInstantly(cue({ motion: 'hop' }), 2, 'smile:1', true, false)).toBe(false);
    expect(fxSwapsInstantly(null, 2, 'smile:1', false, false)).toBe(false);
  });

  it('减少动态:动作不放就不必直接换;有气泡还是直接换', () => {
    expect(fxSwapsInstantly(cue({ motion: 'hop' }), 2, 'smile:1', false, true)).toBe(false);
    expect(fxSwapsInstantly(cue({ motion: 'hop', bubble: FX_BUBBLES[0].id }), 2, 'smile:1', false, true)).toBe(true);
  });
});

describe('motionPlaying:上一个动作还没放完又换了表情,也直接换(旧图不留在底下跟着动)', () => {
  const layer = (...states: AnimationPlayState[]) => ({ getAnimations: () => states.map((playState) => ({ playState })) });

  it('动作正在放:是', () => {
    expect(motionPlaying(layer('running'))).toBe(true);
    expect(motionPlaying(layer('finished', 'running'))).toBe(true);
  });

  it('没有动作、放完了、还没挂上:不是', () => {
    expect(motionPlaying(layer())).toBe(false);
    expect(motionPlaying(layer('finished'))).toBe(false);
    expect(motionPlaying(null)).toBe(false);
  });
});

describe('startMotion:上一个动作还在放又来一个,从眼下的位置接着放(不掉回原位、旧的不再冒出来)', () => {
  const fakeLayer = (running: number) => {
    const cancelled: number[] = [];
    const calls: { frames: Keyframe[]; timing: KeyframeAnimationOptions }[] = [];
    const el = {
      getAnimations: () => Array.from({ length: running }, (_, i) => ({ cancel: () => cancelled.push(i) })),
      animate: (frames: Keyframe[], timing: KeyframeAnimationOptions) => calls.push({ frames, timing }),
    };
    return { el, cancelled, calls };
  };
  const hop = MOTION_FRAMES.hop;

  it('没有在放的:照原样放', () => {
    const { el, cancelled, calls } = fakeLayer(0);
    startMotion(el, hop, () => 'matrix(1, 0, 0, 1, 0, -20)');
    expect(cancelled).toEqual([]);
    expect(calls).toEqual([{ frames: hop.frames, timing: hop.timing }]);
  });

  it('还在放:停掉旧的,第一帧换成眼下的位置,其余照旧', () => {
    const { el, cancelled, calls } = fakeLayer(2);
    startMotion(el, hop, () => 'matrix(1, 0, 0, 1, 0, -20)');
    expect(cancelled).toEqual([0, 1]);
    expect(calls).toHaveLength(1);
    expect(calls[0].frames[0]).toEqual({ transform: 'matrix(1, 0, 0, 1, 0, -20)' });
    expect(calls[0].frames.slice(1)).toEqual(hop.frames.slice(1));
    expect(calls[0].timing).toBe(hop.timing);
  });

  it('还没挂上:什么也不做', () => {
    expect(() => startMotion(null, hop)).not.toThrow();
  });
});
