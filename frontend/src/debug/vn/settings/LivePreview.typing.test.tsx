/* eslint-disable @typescript-eslint/no-explicit-any */
import { act, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_VN_SETTINGS, type VNSettings } from '../vnSettings';
import { LivePreview, type LivePreviewData } from './LivePreview';

// 仓库没装 jsdom:搭一个刚好够 react-dom 挂上 LivePreview 的假页面(元素树、属性、文字)。
// react-dom 一载入就看有没有 document,所以要在 import 之前装好(vi.hoisted 会提到最前面跑)
const { doc } = vi.hoisted(() => {
  class FNode {
    nodeType = 0;
    nodeName = '';
    ownerDocument: any = null;
    parentNode: any = null;
    childNodes: any[] = [];
    get firstChild() {
      return this.childNodes[0] ?? null;
    }
    get lastChild() {
      return this.childNodes[this.childNodes.length - 1] ?? null;
    }
    get nextSibling() {
      const s = this.parentNode?.childNodes;
      return s ? (s[s.indexOf(this) + 1] ?? null) : null;
    }
    get parentElement() {
      return this.parentNode?.nodeType === 1 ? this.parentNode : null;
    }
    appendChild(c: any) {
      c.parentNode?.removeChild(c);
      c.parentNode = this;
      this.childNodes.push(c);
      return c;
    }
    insertBefore(c: any, ref: any) {
      if (!ref) return this.appendChild(c);
      c.parentNode?.removeChild(c);
      this.childNodes.splice(this.childNodes.indexOf(ref), 0, c);
      c.parentNode = this;
      return c;
    }
    removeChild(c: any) {
      const i = this.childNodes.indexOf(c);
      if (i >= 0) this.childNodes.splice(i, 1);
      c.parentNode = null;
      return c;
    }
    get textContent(): string {
      return this.childNodes.map((c) => c.textContent).join('');
    }
    set textContent(v: string) {
      for (const c of this.childNodes) c.parentNode = null;
      this.childNodes = [];
      if (v) this.appendChild(new FText(String(v), this.ownerDocument));
    }
    addEventListener() {}
    removeEventListener() {}
  }
  class FText extends FNode {
    nodeValue: string;
    constructor(v: string, d: any) {
      super();
      this.nodeType = 3;
      this.nodeName = '#text';
      this.nodeValue = v;
      this.ownerDocument = d;
    }
    get textContent() {
      return this.nodeValue;
    }
    set textContent(v: string) {
      this.nodeValue = v;
    }
  }
  class FStyle {
    [k: string]: any;
    setProperty(k: string, v: string) {
      this[k] = v;
    }
    removeProperty(k: string) {
      delete this[k];
    }
  }
  class FElement extends FNode {
    attrs = new Map<string, string>();
    style = new FStyle();
    tagName: string;
    localName: string;
    namespaceURI: string;
    constructor(tag: string, d: any, ns?: string) {
      super();
      this.nodeType = 1;
      this.localName = tag;
      this.tagName = this.nodeName = tag.toUpperCase();
      this.ownerDocument = d;
      this.namespaceURI = ns ?? 'http://www.w3.org/1999/xhtml';
    }
    setAttribute(k: string, v: unknown) {
      this.attrs.set(k, String(v));
    }
    removeAttribute(k: string) {
      this.attrs.delete(k);
    }
    getAttribute(k: string) {
      return this.attrs.get(k) ?? null;
    }
    hasAttribute(k: string) {
      return this.attrs.has(k);
    }
    get className() {
      return this.getAttribute('class') ?? '';
    }
    closest(sel: string) {
      const cls = sel.replace(/^\./, '');
      for (let n: any = this; n?.nodeType === 1; n = n.parentNode) if (n.className.split(/\s+/).includes(cls)) return n;
      return null;
    }
    get clientWidth() {
      return 0;
    }
    get clientHeight() {
      return 0;
    }
    focus() {}
  }
  class FDocument extends FNode {
    body: any;
    constructor() {
      super();
      this.nodeType = 9;
      this.nodeName = '#document';
      this.body = new FElement('body', this);
      this.appendChild(this.body);
    }
    createElement(t: string) {
      return new FElement(t, this);
    }
    createElementNS(ns: string, t: string) {
      return new FElement(t, this, ns);
    }
    createTextNode(v: string) {
      return new FText(v, this);
    }
    get activeElement() {
      return this.body;
    }
  }
  const g = globalThis as any;
  const d = new FDocument();
  g.window = g;
  g.document = d;
  g.HTMLIFrameElement = class {};
  g.ResizeObserver = class {
    observe() {}
    disconnect() {}
  };
  g.Image = class {};
  g.IS_REACT_ACT_ENVIRONMENT = true;
  return { doc: d };
});

// 玻璃框垫的模糊背景要量真实尺寸,假页面量不了,和打字无关
vi.mock('../ui/useFrost', () => ({ useFrost: () => undefined }));

function byClass(n: any, cls: string): any {
  if (n.nodeType === 1 && n.className.split(/\s+/).includes(cls)) return n;
  for (const c of n.childNodes ?? []) {
    const f = byClass(c, cls);
    if (f) return f;
  }
  return null;
}

const SRC = ['「第一句话在这里呢。」', '「第二句。」'];

/** 像游戏画面那样:每 tickMs 重画一次(流式出字时每 100ms 一次),每次现造一份内容一样的 lines(新对象) */
function Host({ settings, tickMs, texts }: { settings: VNSettings; tickMs: number; texts: string[] }) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (tickMs <= 0) return;
    const t = window.setInterval(() => setTick((x) => x + 1), tickMs);
    return () => window.clearInterval(t);
  }, [tickMs]);
  const data: LivePreviewData = { bg: '/bg.png', sprite: null, lines: texts.map((text) => ({ who: '她', text, ja: null })), accentStyle: {} };
  return <LivePreview data={data} settings={settings} />;
}

let root: ReturnType<typeof createRoot> | null = null;
let box: any;
beforeEach(() => {
  vi.useFakeTimers();
  box = doc.createElement('div');
  doc.body.appendChild(box);
});
afterEach(() => {
  act(() => root?.unmount());
  root = null;
  vi.useRealTimers();
});

/** 挂上去走 ms 毫秒,每 10ms 记一次预览里那句是哪句、打出了几个字 */
function play(settings: VNSettings, tickMs: number, ms: number, texts = SRC) {
  root = createRoot(box);
  act(() => root!.render(<Host settings={settings} tickMs={tickMs} texts={texts} />));
  const out: { line: string; shown: number }[] = [];
  for (let t = 0; t < ms; t += 10) {
    act(() => {
      vi.advanceTimersByTime(10);
    });
    const p = byClass(box, 'ga-zh');
    const rest = byClass(p, 'vn-type-rest');
    out.push({ line: p.textContent, shown: [...(p.textContent as string)].length - [...(rest.textContent as string)].length });
  }
  return out;
}

describe('设置页实机预览:游戏画面在后台一直重画(生成回复时每 100ms 一次)', () => {
  it('文字速度「瞬间」:打完停一会儿照样翻到下一句,不会一直停在第一句', () => {
    const s = play(DEFAULT_VN_SETTINGS, 100, 4000);
    expect(new Set(s.map((x) => x.line))).toEqual(new Set(SRC));
  });

  it('文字速度「慢」:一句能打完,不会刚出一两个字就清空重来', () => {
    const s = play({ ...DEFAULT_VN_SETTINGS, textSpeed: 60 }, 100, 2000);
    expect(Math.max(...s.map((x) => x.shown))).toBe([...SRC[0]].length);
    // 打字途中字数只增不减(没被清零)
    const typing = s.slice(0, s.findIndex((x) => x.shown === [...SRC[0]].length) + 1);
    expect(typing.every((x, i) => i === 0 || x.shown >= typing[i - 1].shown)).toBe(true);
  });

  it('只有一句时打完就停着,不会每隔两秒又从头打', () => {
    const s = play({ ...DEFAULT_VN_SETTINGS, textSpeed: 60 }, 100, 6000, [SRC[0]]);
    const full = [...SRC[0]].length;
    const doneAt = s.findIndex((x) => x.shown === full);
    expect(doneAt).toBeGreaterThan(0);
    expect(s.slice(doneAt).every((x) => x.shown === full)).toBe(true);
  });
});
