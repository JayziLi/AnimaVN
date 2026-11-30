import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

// api.ts 加载时就要读地址栏(后端地址跟着 hostname 走),测试环境没有 location
let filenameFromDisposition: (h: string) => string | null;
let api: typeof import('./api');
afterEach(() => vi.unstubAllGlobals());
beforeAll(async () => {
  (globalThis as { location?: unknown }).location ??= { hostname: 'localhost' };
  api = await import('./api');
  ({ filenameFromDisposition } = api);
});

describe('filenameFromDisposition', () => {
  it('prefers the UTF-8 filename* over the ASCII fallback', () => {
    const h = `attachment; filename="Amiya - .jsonl"; filename*=UTF-8''${encodeURIComponent('阿米娅 - 草地.jsonl')}`;
    expect(filenameFromDisposition(h)).toBe('阿米娅 - 草地.jsonl');
  });

  it('falls back to the plain filename', () => {
    expect(filenameFromDisposition('attachment; filename="chat-tree.zip"')).toBe('chat-tree.zip');
  });

  it('survives a broken percent-encoding and an empty header', () => {
    expect(filenameFromDisposition(`attachment; filename="a.jsonl"; filename*=UTF-8''%E9%9`)).toBe('a.jsonl');
    expect(filenameFromDisposition('')).toBeNull();
  });
});

describe('sceneWidthFor(背景要多宽)', () => {
  it('手机不管屏幕多清楚都是 1280', () => {
    expect(api.sceneWidthFor(true, 1170, 3)).toBe(1280);
  });

  it('普通 1080p 屏(含缩放 125% 的笔记本)是 1920', () => {
    expect(api.sceneWidthFor(false, 1920, 1)).toBe(1920);
    expect(api.sceneWidthFor(false, 1536, 1.25)).toBe(1920);
  });

  it('2K、4K 屏是 2560', () => {
    expect(api.sceneWidthFor(false, 2560, 1)).toBe(2560);
    expect(api.sceneWidthFor(false, 2560, 1.5)).toBe(2560);
  });
});

describe('asset urls', () => {
  const sprite = {
    id: 's1',
    pack_id: 'p1',
    label: '平静',
    aliases: [],
    description: '',
    has_image: true,
    image_version: 7,
    sort: 0,
    enabled: true,
    face_scan: null,
  };
  const bg = {
    id: 'a1',
    pack_id: 'p2',
    kind: 'bg' as const,
    label: '教室',
    aliases: [],
    description: '',
    has_file: true,
    mime: 'image/png',
    size: 1,
    file_version: 9,
    focus_x: 50,
    bgm_id: null,
    sort: 0,
    enabled: true,
  };
  const sha = 'ab'.repeat(32);

  it('uses the blob store when the sha is known', () => {
    const spriteUrl = api.spriteImageUrl({ ...sprite, image_sha: sha }) ?? '';
    expect(spriteUrl.split('?')[0].endsWith(`/api/blobs/${sha}`)).toBe(true);
    expect(spriteUrl.split('?')[1]).toMatch(/^w=[0-9]+$/);
    expect(api.sceneFileUrl({ ...bg, data_sha: sha })?.endsWith(`/api/blobs/${sha}`)).toBe(true);
    expect(api.sceneThumbUrl({ ...bg, data_sha: sha }, 64)?.endsWith(`/api/blobs/${sha}?w=64`)).toBe(true);
  });

  it('keeps the old per-row addresses without a sha', () => {
    expect(api.spriteImageUrl(sprite)).toContain('/api/sprite-packs/p1/sprites/s1/image?v=7&w=');
    expect(api.sceneThumbUrl({ ...bg, data_sha: null }, 64)?.endsWith('/assets/a1/file?v=9&w=64')).toBe(true);
    expect(api.spriteImageUrl({ ...sprite, has_image: false, image_sha: sha })).toBeNull();
  });

  it('rounds small sizes up to a thumbnail step, never 96 or 160 (title colour picking uses those)', () => {
    vi.stubGlobal('window', { devicePixelRatio: 1 });
    expect(api.thumbWidth(26)).toBe(128);
    expect(api.thumbWidth(56)).toBe(128);
    expect(api.thumbWidth(129)).toBe(240);
    expect(api.thumbWidth(640)).toBe(640);
    expect(api.thumbWidth(641)).toBeNull();
    for (let w = 1; w <= 640; w++) expect([96, 160]).not.toContain(api.thumbWidth(w));
  });

  it('counts the screen pixel ratio', () => {
    vi.stubGlobal('window', { devicePixelRatio: 2 });
    expect(api.thumbWidth(56)).toBe(128);
    expect(api.thumbWidth(100)).toBe(240);
    expect(api.thumbWidth(400)).toBeNull();
  });

  it('gives a small sprite address, or the full one when the box is too big for any step', () => {
    vi.stubGlobal('window', { devicePixelRatio: 1 });
    expect(api.spriteThumbUrl({ ...sprite, image_sha: sha }, 56)?.endsWith(`/api/blobs/${sha}?w=128`)).toBe(true);
    expect(api.spriteThumbUrl(sprite, 300)?.endsWith('/api/sprite-packs/p1/sprites/s1/image?v=7&w=320')).toBe(true);
    expect(api.spriteThumbUrl({ ...sprite, image_sha: sha }, 2000)).toBe(api.spriteImageUrl({ ...sprite, image_sha: sha }));
    expect(api.spriteThumbUrl({ ...sprite, has_image: false }, 56)).toBeNull();
  });
});

describe('exportPackUrl', () => {
  it('points at the single-pack export with an encoded id', () => {
    expect(api.exportPackUrl('scene', 'a b')).toBe('http://localhost:8000/api/export/pack/scene/a%20b');
  });
});

describe('stream completion and cancellation', () => {
  const encode = (text: string) => new TextEncoder().encode(text);
  const done = { total_ms: 10, reasoning_type: null, reasoning_ms: null };

  it('finishes on the done frame even if the server keeps the connection open', async () => {
    const cancel = vi.fn();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(encode(`event: delta\ndata: {"text":"Hello"}\n\nevent: done\ndata: ${JSON.stringify(done)}\n\n`));
      },
      cancel,
    }))));
    const onDelta = vi.fn();
    await expect(api.debugApi.streamComplete([], undefined, undefined, undefined, { onDelta })).resolves.toEqual(done);
    expect(onDelta).toHaveBeenCalledExactlyOnceWith('Hello');
    expect(cancel).toHaveBeenCalledOnce();
  });

  it('stops a stalled reader and allows the next generation to complete', async () => {
    const cancel = vi.fn();
    const controller = new AbortController();
    const onDelta = vi.fn(() => controller.abort());
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response(new ReadableStream({
      start(stream) { stream.enqueue(encode('event: delta\ndata: {"text":"Partial"}\n\n')); },
      cancel,
    }))).mockResolvedValueOnce(new Response(`event: done\ndata: ${JSON.stringify(done)}\n\n`));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api.debugApi.streamComplete([], undefined, undefined, controller.signal, { onDelta })).rejects.toMatchObject({ name: 'AbortError' });
    expect(cancel).toHaveBeenCalledOnce();
    await expect(api.debugApi.streamComplete([], undefined, undefined, new AbortController().signal, {})).resolves.toEqual(done);
  });
});
