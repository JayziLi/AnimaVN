/**
 * 插件页语音「念一下」:合成要几秒到几十秒,等的时候离开这一页(关菜单回游戏、换音色、换页),
 * 合成回来不能再放 —— 试念和游戏念台词用的是同一个 voicePlayer,一放就把游戏正在念 / 等着念的那句掐掉。
 * 前端测试跑在 node 里,没有 DOM:react 的几个 hook 换成下面的迷你运行时,组件当普通函数调;
 * 合成接口、音频解码、播放器都换成假的。
 */
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { VoiceProfile } from '../../../lib/api';

/** 迷你 hooks 运行时:一次只挂一个组件;render 完按依赖变没变跑 effect;unmount 跑全部清理 */
const rt = vi.hoisted(() => {
  type Deps = readonly unknown[] | undefined;
  interface Slot {
    ready?: boolean;
    value?: unknown;
    deps?: Deps;
    cleanup?: () => void;
    effect?: () => void | (() => void);
  }
  let slots: Slot[] = [];
  let at = 0;
  let queued: (() => void)[] = [];
  const changed = (a: Deps, b: Deps) => !a || !b || a.length !== b.length || a.some((x, k) => !Object.is(x, b[k]));
  const next = (): Slot => (slots[at++] ??= {});
  const useState = (init: unknown) => {
    const s = next();
    if (!s.ready) {
      s.ready = true;
      s.value = typeof init === 'function' ? (init as () => unknown)() : init;
    }
    const set = (v: unknown) => {
      s.value = typeof v === 'function' ? (v as (p: unknown) => unknown)(s.value) : v;
    };
    return [s.value, set];
  };
  const useRef = (init: unknown) => {
    const s = next();
    if (!s.ready) {
      s.ready = true;
      s.value = { current: init };
    }
    return s.value;
  };
  const useMemo = (fn: () => unknown, deps: Deps) => {
    const s = next();
    if (!s.ready || changed(s.deps, deps)) {
      s.ready = true;
      s.value = fn();
      s.deps = deps;
    }
    return s.value;
  };
  const useEffect = (fn: () => void | (() => void), deps?: Deps) => {
    const s = next();
    if (s.ready && !changed(s.deps, deps)) return;
    s.ready = true;
    s.deps = deps;
    s.effect = fn;
    queued.push(() => {
      s.cleanup?.();
      const c = fn();
      s.cleanup = typeof c === 'function' ? c : undefined;
    });
  };
  return {
    useState,
    useRef,
    useMemo,
    useEffect,
    /** 开发模式 StrictMode 那样:状态留着,effect 先全部清理、再全部重跑一遍 */
    strictRemount() {
      slots.forEach((s) => s.cleanup?.());
      slots.forEach((s) => {
        if (!s.effect) return;
        const c = s.effect();
        s.cleanup = typeof c === 'function' ? c : undefined;
      });
    },
    render<T>(body: () => T): T {
      at = 0;
      queued = [];
      const out = body();
      const run = queued;
      queued = [];
      run.forEach((f) => f());
      return out;
    },
    unmount() {
      slots.forEach((s) => s.cleanup?.());
      slots = [];
    },
  };
});

vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  useState: rt.useState,
  useRef: rt.useRef,
  useMemo: rt.useMemo,
  useEffect: rt.useEffect,
}));

/** 假的合成、解码、播放器:合成压着不回,测试自己放行 */
const fake = vi.hoisted(() => ({
  answer: [] as ((r: { audio: ArrayBuffer; emotion: string }) => void)[],
  played: 0,
  stopped: 0,
}));

vi.mock('../../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/api')>()),
  debugApi: {
    speak: () => new Promise((resolve) => fake.answer.push(resolve)),
  },
}));
vi.mock('../../../vn/voice', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../vn/voice')>()),
  voicePlayer: {
    playBuffer: async () => {
      fake.played += 1;
    },
    stop: () => {
      fake.stopped += 1;
    },
  },
}));

// 进度条用 requestAnimationFrame:node 里没有,给个不跑的
globalThis.requestAnimationFrame ??= (() => 0) as typeof requestAnimationFrame;
globalThis.cancelAnimationFrame ??= (() => {}) as typeof cancelAnimationFrame;

// 解锁、解码换成假的(别的模块加载时要调真 audioBus 的 setLevel,所以只换这两样)
const { audioBus } = await import('../../../vn/audioBus');
vi.spyOn(audioBus, 'unlock').mockImplementation(() => {});
vi.spyOn(audioBus, 'context', 'get').mockReturnValue({
  decodeAudioData: async () => ({ duration: 1, getChannelData: () => new Float32Array(64) }),
} as unknown as AudioContext);

const { VoicePreview } = await import('./VoicePreview');

const main: VoiceProfile = {
  id: 'v1',
  name: '她的声音',
  aliases: [],
  connection_id: 'c1',
  gpt_weights: '',
  sovits_weights: '',
  ref_path: '',
  text_lang: 'zh',
  speed: 1,
  params: {} as VoiceProfile['params'],
  emotions: [],
  card_count: 1,
};

const flush = () => new Promise<void>((r) => setTimeout(r, 0));

/** 在画出来的元素树里找「念一下」那个按钮,点它 */
function clickSpeak(tree: ReactElement) {
  const walk = (n: unknown): (() => void) | null => {
    if (Array.isArray(n)) {
      for (const x of n) {
        const hit = walk(x);
        if (hit) return hit;
      }
      return null;
    }
    if (!n || typeof n !== 'object' || !('props' in n)) return null;
    const props = (n as { props: Record<string, unknown> }).props;
    if (props.children === '念一下' && typeof props.onClick === 'function') return props.onClick as () => void;
    return walk(props.children);
  };
  const click = walk(tree);
  if (!click) throw new Error('没找到「念一下」');
  click();
}

afterEach(() => {
  rt.unmount();
  fake.answer.length = 0;
  fake.played = 0;
  fake.stopped = 0;
});

describe('VoicePreview:念一下还在合成时离开这一页', () => {
  it('离开以后合成才回来:不放,游戏里正在念的那句不被掐', async () => {
    clickSpeak(rt.render(() => VoicePreview({ main })));
    expect(fake.answer).toHaveLength(1);
    // 关菜单回游戏:这一页卸掉
    rt.unmount();
    fake.answer[0]({ audio: new ArrayBuffer(8), emotion: '平静' });
    await flush();
    await flush();
    expect(fake.played).toBe(0);
  });

  it('一直开着:合成回来照常放', async () => {
    clickSpeak(rt.render(() => VoicePreview({ main })));
    fake.answer[0]({ audio: new ArrayBuffer(8), emotion: '平静' });
    await flush();
    await flush();
    expect(fake.played).toBe(1);
  });

  it('开发模式先挂、卸、再挂一遍(StrictMode)以后:照样念得出来', async () => {
    const tree = rt.render(() => VoicePreview({ main }));
    rt.strictRemount();
    clickSpeak(tree);
    fake.answer[0]({ audio: new ArrayBuffer(8), emotion: '平静' });
    await flush();
    await flush();
    expect(fake.played).toBe(1);
  });
});
