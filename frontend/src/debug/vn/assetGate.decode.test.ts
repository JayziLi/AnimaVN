import { afterAll, describe, expect, it, vi } from 'vitest';
import { decodeImage, isDecoded, isSettled } from './assetGate';

// node 里没有 Image:换一个假的。设 src 后下一拍「下载完」,decode() 按地址决定成不成功
const decodeCalls: string[] = [];
class FakeImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  naturalWidth = 0;
  naturalHeight = 0;
  private _src = '';
  get src() {
    return this._src;
  }
  set src(v: string) {
    this._src = v;
    queueMicrotask(() => {
      this.naturalWidth = 100;
      this.naturalHeight = 200;
      this.onload?.();
    });
  }
  decode(): Promise<void> {
    decodeCalls.push(this._src);
    return this._src.includes('bad') ? Promise.reject(new Error('EncodingError')) : Promise.resolve();
  }
}

// assetGate 只在调用时才 new Image(),import 之后再换也来得及
vi.stubGlobal('Image', FakeImage);
afterAll(() => {
  vi.unstubAllGlobals();
});

const decodesOf = (src: string) => decodeCalls.filter((s) => s === src).length;
const settle = () => new Promise((r) => setTimeout(r, 0));

// 假的 document:只要 visibilityState 和 visibilitychange。assetGate 第一次 decodeImage 时才挂监听,
// 所以前面几条测试(没有 document)不受影响;所有用它的测试共用同一份(监听只挂一次)
let doc: { set: (s: 'hidden' | 'visible') => void } | null = null;
function fakeDocument() {
  if (doc) return doc;
  const listeners: (() => void)[] = [];
  const d = {
    visibilityState: 'visible' as 'hidden' | 'visible',
    addEventListener: (type: string, fn: () => void) => {
      if (type === 'visibilitychange') listeners.push(fn);
    },
  };
  vi.stubGlobal('document', d);
  doc = {
    set: (s) => {
      d.visibilityState = s;
      for (const fn of listeners) fn();
    },
  };
  return doc;
}

describe('decodeImage:换上去之前先把这一张解码好(挂上 <img> 那一帧不用现解)', () => {
  it('先下载、再解码,好了以后记成已解码', async () => {
    expect(isDecoded('/a.webp')).toBe(false);
    await decodeImage('/a.webp');
    expect(isSettled('/a.webp')).toBe(true);
    expect(isDecoded('/a.webp')).toBe(true);
    expect(decodesOf('/a.webp')).toBe(1);
  });

  it('同一张同时要好几次:只解一次', async () => {
    await Promise.all([decodeImage('/b.webp'), decodeImage('/b.webp'), decodeImage('/b.webp')]);
    await decodeImage('/b.webp');
    expect(decodesOf('/b.webp')).toBe(1);
  });

  it('坏图解不了:照样放行,不能把换图卡住', async () => {
    await expect(decodeImage('/bad.webp')).resolves.toBeUndefined();
    expect(isDecoded('/bad.webp')).toBe(true);
  });

  it('只留最近 8 张:更早的放掉,再要时重新解', async () => {
    const srcs = Array.from({ length: 10 }, (_, i) => `/lru-${i}.webp`);
    for (const s of srcs) await decodeImage(s);
    expect(srcs.map(isDecoded)).toEqual([false, false, true, true, true, true, true, true, true, true]);
    await decodeImage(srcs[0]);
    expect(decodesOf(srcs[0])).toBe(2);
    expect(isDecoded(srcs[0])).toBe(true);
    expect(isDecoded(srcs[2])).toBe(false);
  });

  it('窗口藏起来:清单清空(浏览器会扔掉解好的位图);回来时把原来那几张重新解一遍', async () => {
    const doc = fakeDocument();
    await decodeImage('/vis-a.webp');
    await decodeImage('/vis-b.webp');
    doc.set('hidden');
    expect(isDecoded('/vis-a.webp')).toBe(false);
    expect(isDecoded('/vis-b.webp')).toBe(false);
    doc.set('visible');
    await settle();
    expect(isDecoded('/vis-a.webp')).toBe(true);
    expect(isDecoded('/vis-b.webp')).toBe(true);
    expect(decodesOf('/vis-a.webp')).toBe(2);
  });

  it('解到一半藏起来:那份不算;还藏着就不记,回来再解', async () => {
    const doc = fakeDocument();
    const p = decodeImage('/vis-mid.webp');
    doc.set('hidden');
    await p;
    expect(isDecoded('/vis-mid.webp')).toBe(false);
    doc.set('visible');
    await settle();
    expect(isDecoded('/vis-mid.webp')).toBe(true);
  });

  it('解到一半藏起来又马上回来:等着换图的要等重新解好的那份', async () => {
    const doc = fakeDocument();
    const p = decodeImage('/vis-back.webp');
    doc.set('hidden');
    doc.set('visible');
    await p;
    expect(isDecoded('/vis-back.webp')).toBe(true);
    expect(decodesOf('/vis-back.webp')).toBe(2);
  });

  it('刚用过的往后排,不会先被放掉', async () => {
    const srcs = Array.from({ length: 8 }, (_, i) => `/recent-${i}.webp`);
    for (const s of srcs) await decodeImage(s);
    await decodeImage(srcs[0]);
    await decodeImage('/recent-new.webp');
    expect(isDecoded(srcs[0])).toBe(true);
    expect(isDecoded(srcs[1])).toBe(false);
    expect(decodesOf(srcs[0])).toBe(1);
  });
});
