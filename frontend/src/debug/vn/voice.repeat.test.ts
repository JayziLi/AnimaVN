import { beforeEach, describe, expect, it, vi } from 'vitest';

// 关了「翻页停语音」时连着两句一模一样的台词(同一个声音、同样表情、同样的字,语音是同一段):
// 第二句接着念第一句那段,不该在后台别的句子合成完时再从头念一遍。

// ---- 假的 Web Audio:node 里没有 AudioContext,只记下建了几段声音 ----

class FakeParam {
  value = 1;
  setTargetAtTime() {}
  cancelScheduledValues() {}
}

class FakeNode {
  connect<T>(n: T): T {
    return n;
  }
  disconnect() {}
}

class FakeGain extends FakeNode {
  gain = new FakeParam();
}

/** 建出来的每一段声音(一段 = 从头念一遍) */
let sources: FakeSource[] = [];

class FakeSource extends FakeNode {
  buffer: unknown = null;
  onended: (() => void) | null = null;
  starts = 0;
  start() {
    this.starts++;
  }
  stop() {}
}

class FakeContext {
  state = 'running';
  currentTime = 0;
  destination = new FakeNode();
  resume = async () => {};
  suspend = async () => {};
  createGain() {
    return new FakeGain();
  }
  createBufferSource() {
    const s = new FakeSource();
    sources.push(s);
    return s;
  }
  decodeAudioData() {
    return Promise.resolve({ duration: 1 });
  }
}

// audioBus 建 AudioContext 时才读 window.AudioContext
vi.stubGlobal('window', { AudioContext: FakeContext });

let api: typeof import('../lib/api');
let voice: typeof import('./voice');
let keyOf: typeof import('../plugins/voice').voiceKey;
/** 后端还没回的合成请求:按台词放行 */
let waiting: Map<string, () => void>;

// 播放器是单例:每个用例重新载一份,上一个用例留下的句子、正在合成的请求不串过来
beforeEach(async () => {
  vi.resetModules();
  sources = [];
  waiting = new Map();
  api = await import('../lib/api');
  const bus = await import('./audioBus');
  voice = await import('./voice');
  keyOf = (await import('../plugins/voice')).voiceKey;
  bus.audioBus.unlock();
  vi.spyOn(api.debugApi, 'speak').mockImplementation(
    (req) =>
      new Promise((resolve) => {
        waiting.set(req.text, () => resolve({ audio: new ArrayBuffer(8), cache: 'miss', emotion: '平静', mode: 'ref', ms: 1 }));
      }),
  );
});

const flush = () => new Promise((r) => setTimeout(r, 0));

/** 后端把这句合成好了 */
async function release(text: string) {
  await vi.waitFor(() => expect(waiting.has(text)).toBe(true));
  waiting.get(text)?.();
  waiting.delete(text);
  await flush();
  await flush();
}

const say = (text: string) => ({ profile_id: 'p', emotion: null, text });

/** 照 useVoiceLine 换句时的顺序:翻页停语音开着先停,关着只是不再等上一句;这句要念就「好了就放」 */
function enter(plans: ReturnType<typeof say>[], line: number, interrupt: boolean) {
  voice.voicePlayer.want(plans.slice(line));
  if (interrupt) voice.voicePlayer.stop();
  else voice.voicePlayer.cancelPending();
  voice.voicePlayer.play(keyOf(plans[line]));
}

/** 正在念的那段念完了 */
function endCurrent() {
  sources[sources.length - 1].onended?.();
}

describe('关了「翻页停语音」时,连着两句一样的台词', () => {
  const plans = [say('嗯。'), say('嗯。'), say('后面那句。')];

  it('第一句还在念就翻到第二句:接着念那一段,后面的句子合成好时不再从头念一遍', async () => {
    enter(plans, 0, false);
    await release('嗯。');
    expect(sources).toHaveLength(1);
    enter(plans, 1, false);
    expect(voice.voicePlayer.getSnapshot().speaking).toBe(keyOf(plans[1]));
    endCurrent();
    await release('后面那句。');
    expect(sources).toHaveLength(1);
  });

  it('念到一半把「翻页停语音」从开改成关:同样不会过一会儿再念一遍', async () => {
    enter(plans, 0, true);
    await release('嗯。');
    expect(sources).toHaveLength(1);
    // 设置改了,换句那个 effect 重跑一次(句子没换)
    voice.voicePlayer.cancelPending();
    voice.voicePlayer.play(keyOf(plans[0]));
    endCurrent();
    await release('后面那句。');
    expect(sources).toHaveLength(1);
  });

  it('对照:开着「翻页停语音」翻到第二句,立刻从头念一遍,之后不再多念', async () => {
    enter(plans, 0, true);
    await release('嗯。');
    enter(plans, 1, true);
    await flush();
    expect(sources).toHaveLength(2);
    endCurrent();
    await release('后面那句。');
    expect(sources).toHaveLength(2);
  });

  it('对照:第一句念完了才翻到下一句,只念下一句', async () => {
    enter(plans, 0, false);
    await release('嗯。');
    endCurrent();
    enter(plans, 2, false);
    await release('后面那句。');
    expect(sources).toHaveLength(2);
    expect(sources.every((s) => s.starts === 1)).toBe(true);
  });
});
